(async function projectRefresh({tools, text}, {workspace, move, count}) {
  // Always verify the intended existing library before making a connector call.
  const stop = "Project verification failed. Stop and open a new draft in the intended library.";
  if (typeof workspace !== "string" || !/^[a-f0-9]{16}$/.test(workspace) ||
      (move !== undefined && (typeof move !== "string" || !/^[a-f0-9]{64}$/.test(move) ||
        !Number.isInteger(count) || count < 1 || count > 50))) throw Error(stop);
  const command = "python3 -B project_sync.py --workspace " + workspace;
  async function check(consume = false) {
    const status = await tools.exec_command({
      cmd: command + (move ? " --move " + move : "") + (consume ? " --consume" : ""),
      max_output_tokens: 10000,
    });
    if (status.exit_code !== 0) throw Error(stop);
    let data;
    try { data = JSON.parse(status.output); } catch { throw Error(stop); }
    if (data.workspace !== workspace || typeof data.previous !== "string" ||
        !/^(?:[0-9a-f]{32})?$/.test(data.previous) ||
        (move && (data.plan?.chats?.length !== count || !data.plan?.target?.id))) throw Error(stop);
    return data;
  }
  const start = await check();
  const incomplete = "ChatGPT listing incomplete. The previous project list is unchanged. Refresh again later.";
  function unpack(reply) {
    if (!reply || reply.isError) throw Error(incomplete);
    if (reply.structuredContent) return reply.structuredContent;
    try { return JSON.parse(reply.content.find(item => item.type === "text").text); }
    catch { throw Error(incomplete); }
  }
  async function inventory() {
    const {projects: listing} = unpack(await tools.mcp__codex_app__list_projects({}));
    if (!Array.isArray(listing)) throw Error(incomplete);
    const projects = new Map(), members = new Map();
    for (const item of listing) {
      if (item.projectKind !== "chatgpt") continue;
      if (!item.projectId || typeof item.label !== "string" || !item.label.trim() ||
          projects.has(item.projectId)) throw Error(incomplete);
      projects.set(item.projectId, item.label);
    }
    // Some project chats only appear in the project's own active list.
    // Archived history only supports the account-wide query.
    const scopes = [{archived: false}, {archived: true},
      ...Array.from(projects.keys(), projectId => ({archived: false, projectId}))];
    for (const scope of scopes) {
      const seen = new Set();
      let cursor;
      do {
        const page = unpack(await tools.mcp__codex_app__list_threads({
          source: "chatgpt", mode: "history", ...scope, limit: 50, ...(cursor ? {cursor} : {}),
        }));
        if (!Array.isArray(page.threads)) throw Error(incomplete);
        for (const {id, projectId} of page.threads) {
          if (typeof id !== "string" || !id || !(projectId === null ||
              (typeof projectId === "string" && projectId)) ||
              (scope.projectId && scope.projectId !== projectId) ||
              (members.has(id) && members.get(id) !== projectId &&
                !(scope.projectId && members.get(id) === null))) throw Error(incomplete);
          members.set(id, projectId);
        }
        cursor = page.nextCursor;
        if (cursor && (typeof cursor !== "string" || seen.has(cursor))) throw Error(incomplete);
        seen.add(cursor);
      } while (cursor);
    }
    return {projects, members};
  }
  async function publish({projects, members}) {
    const failure = "Unable to update the local project list. Reopen the library and refresh.";
    const pipe = await tools.exec_command({
      cmd: "stty -echo -icanon -ixon -icrnl min 1 time 0 && exec " + command +
        " --receive" + (start.previous ? " --previous " + start.previous : ""),
      tty: true, yield_time_ms: 1000, max_output_tokens: 100,
    });
    if (!pipe.session_id || !pipe.output.includes("READY")) throw Error(failure);
    const data = JSON.stringify({projects: Object.fromEntries(projects), members: Object.fromEntries(members)}) + "\n";
    for (let i = 0; i < data.length;) {
      let end = Math.min(i + 64000, data.length);
      if (/[\uD800-\uDBFF]/.test(data[end - 1])) end--;
      const result = await tools.write_stdin({
        session_id: pipe.session_id, chars: data.slice(i, end), yield_time_ms: 10, max_output_tokens: 100,
      });
      if (result.exit_code !== undefined) throw Error(failure);
      i = end;
    }
    const done = await tools.write_stdin({
      session_id: pipe.session_id, chars: "END\n", yield_time_ms: 3000, max_output_tokens: 100,
    });
    if (!done.output.includes("COMPLETE")) throw Error(failure);
    text({projects: projects.size, chats: members.size, inProjects: [...members.values()].filter(id => projects.has(id)).length});
  }
  let snapshot = await inventory();
  if (move) {
    const {target, chats} = start.plan;
    if (snapshot.projects.get(target.id) !== target.name) throw Error(stop);
    const eligible = chats.filter(id => snapshot.members.get(id) === null);
    const live = await check(true);
    if (JSON.stringify(live) !== JSON.stringify(start)) throw Error(stop);
    let attempts = 0;
    try {
      for (const threadId of eligible) {
        attempts++;
        const result = await tools.mcp__codex_app__move_thread_to_project({
          source: "chatgpt", projectId: target.id, threadId,
        });
        if (!result || result.isError || result.structuredContent?.success === false) break;
      }
    } catch {
      // An interrupted move may have reached ChatGPT. Never retry it automatically.
    }
    text({reviewed: count, skipped: count - eligible.length, attempted: attempts});
    if (attempts) {
      try { snapshot = await inventory(); }
      catch { throw Error("Moves attempted but results are unverified. Refresh the list before reviewing again."); }
    }
    const verified = eligible.slice(0, attempts).filter(id => snapshot.members.get(id) === target.id).length;
    text({verified, unconfirmed: attempts - verified, unattempted: eligible.length - attempts});
  }
  await publish(snapshot);
})
