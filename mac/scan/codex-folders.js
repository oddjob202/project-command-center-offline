(async function syncCodexFolders({ tools, text }, { workspace, database, preview = false }) {
  const stop = "Workspace verification failed. Stop and open a fresh draft from the intended library.";
  const incomplete = "Codex project listing incomplete. No folder links changed.";
  if (typeof workspace !== "string" || !/^[0-9a-f]{16}$/.test(workspace)) throw Error(stop);
  const quote = value => "'" + value.replace(/'/g, "'\\''") + "'";
  const args = " --workspace " + workspace + (database ? " --database " + quote(database) : "");
  const verify = await tools.exec_command({cmd:"python3 -B scan_library.py --prepare" + args});
  if (verify.exit_code !== 0 || verify.output.trim() !== "Workspace verified.") throw Error(stop);
  function data(result) {
    if (result.isError) throw Error(incomplete);
    try {
      return result.structuredContent ?? JSON.parse(result.content.find(c => c.type === "text").text);
    } catch { throw Error(incomplete); }
  }

  // Only the local host's projects and Codex membership IDs cross into the
  // library. No ChatGPT projects, remote machines, titles of chats or messages.
  const listing = data(await tools.mcp__codex_app__list_projects({}));
  if (!Array.isArray(listing.projects) || listing.nextCursor) throw Error(incomplete);
  const projects = new Map();
  for (const p of listing.projects) {
    if (p.projectKind !== "local" || p.hostId !== "local") continue;
    if (!p.projectId || projects.has(p.projectId) || !p.label) throw Error(incomplete);
    const roots = [...new Set([p.path, ...(p.rootPaths ?? [])].filter(Boolean))];
    if (!roots.length || !roots.every(path => typeof path === "string" && path.startsWith("/"))) throw Error(incomplete);
    projects.set(p.projectId, { id: p.projectId, label: p.label, roots });
  }
  const members = new Map();
  for (const archived of [false, true]) {
    let cursor;
    const pages = new Set();
    do {
      const page = data(await tools.mcp__codex_app__list_threads({
        mode:"history", source:"codex", limit:50, archived, ...(cursor ? {cursor} : {}),
      }));
      if (!Array.isArray(page.threads)) throw Error(incomplete);
      for (const t of page.threads) {
        if (t.hostId !== "local" || !t.projectId) continue;
        if (!t.id || (members.has(t.id) && members.get(t.id) !== t.projectId)) throw Error(incomplete);
        // Unknown project IDs must never fall back to a different local folder.
        members.set(t.id, t.projectId);
      }
      cursor = page.nextCursor;
      if (cursor && (typeof cursor !== "string" || pages.has(cursor))) throw Error(incomplete);
      pages.add(cursor);
    } while (cursor);
  }
  const payload = JSON.stringify({ projects:[...projects.values()], members:[...members] }) + "\n";
  const pipe = await tools.exec_command({
    cmd: "stty -echo -icanon -ixon -icrnl min 1 time 0 && exec python3 -B codex_desktop.py" +
      args + (preview ? " --preview" : ""),
    tty:true, yield_time_ms:1000, max_output_tokens:120,
  });
  if (pipe.output.includes("VERIFICATION_FAILED")) throw Error(stop);
  if (!pipe.session_id || !pipe.output.includes("READY")) throw Error(incomplete);
  let response = "";
  let job;
  for (let start = 0; start < payload.length;) {
    let end = Math.min(start + 64000, payload.length);
    if (/[\uD800-\uDBFF]/.test(payload[end-1])) end--;
    job = await tools.write_stdin({
      session_id:pipe.session_id, chars:payload.slice(start,end),
      yield_time_ms:end === payload.length ? 5000 : 10, max_output_tokens:500,
    });
    response += job.output || "";
    if (job.exit_code !== undefined && end !== payload.length) throw Error(incomplete);
    start = end;
  }
  while (job.session_id) {
    job = await tools.write_stdin({session_id:job.session_id, chars:"", yield_time_ms:5000, max_output_tokens:500});
    response += job.output || "";
  }
  if (response.includes("VERIFICATION_FAILED")) throw Error(stop);
  if (job.exit_code !== 0) throw Error(incomplete);
  let counts;
  try { counts = JSON.parse(response); } catch { throw Error(incomplete); }
  if (!counts || !Object.values(counts).every(Number.isInteger)) throw Error(incomplete);
  text({codexFolders:counts, preview});
  return counts;
})
