"use strict";

// Local daylight estimates based on NOAA's solar calculations (Meeus).
// https://gml.noaa.gov/grad/solcalc/calcdetails.html
const bannerSun = (() => {
  const cities = [
    ["brownsville", "Brownsville, Texas", 25.9017, -97.4975, "America/Chicago"],
    ["anchorage", "Anchorage, Alaska", 61.218, -149.9, "America/Anchorage"],
    ["auckland", "Auckland, New Zealand", -36.849, 174.763, "Pacific/Auckland"],
    ["buenos-aires", "Buenos Aires, Argentina", -34.604, -58.382, "America/Argentina/Buenos_Aires"],
    ["cape-town", "Cape Town, South Africa", -33.925, 18.424, "Africa/Johannesburg"],
    ["chicago", "Chicago, Illinois", 41.878, -87.63, "America/Chicago"],
    ["delhi", "Delhi, India", 28.614, 77.209, "Asia/Kolkata"],
    ["dubai", "Dubai, UAE", 25.205, 55.271, "Asia/Dubai"],
    ["honolulu", "Honolulu, Hawaii", 21.307, -157.858, "Pacific/Honolulu"],
    ["london", "London, UK", 51.507, -0.128, "Europe/London"],
    ["los-angeles", "Los Angeles, California", 34.052, -118.244, "America/Los_Angeles"],
    ["mexico-city", "Mexico City, Mexico", 19.433, -99.133, "America/Mexico_City"],
    ["new-york", "New York, New York", 40.713, -74.006, "America/New_York"],
    ["paris", "Paris, France", 48.857, 2.352, "Europe/Paris"],
    ["reykjavik", "Reykjavík, Iceland", 64.147, -21.943, "Atlantic/Reykjavik"],
    ["rio", "Rio de Janeiro, Brazil", -22.907, -43.173, "America/Sao_Paulo"],
    ["singapore", "Singapore", 1.352, 103.82, "Asia/Singapore"],
    ["sydney", "Sydney, Australia", -33.869, 151.209, "Australia/Sydney"],
    ["tokyo", "Tokyo, Japan", 35.676, 139.65, "Asia/Tokyo"],
    ["tromso", "Tromsø, Norway", 69.649, 18.955, "Europe/Oslo"],
  ].map(([id, name, lat, lon, zone]) => ({id, name, lat, lon, zone}));

  const rad = Math.PI / 180, cycle = 86400000;
  const wrap = angle => ((angle + 180) % 360 + 360) % 360 - 180;
  const {sin, cos, tan, asin} = Math;

  function subsolar(ms) {
    // Julian centuries from J2000. Longitudes are positive east of Greenwich.
    const t = (ms / cycle - 10957.5) / 36525;
    const L = (280.46646 + t * (36000.76983 + .0003032 * t)) * rad;
    const M = (357.52911 + t * (35999.05029 - .0001537 * t)) * rad;
    const e = .016708634 - t * (.000042037 + .0000001267 * t);
    const center = (1.914602 - t * (.004817 + .000014 * t)) * sin(M)
      + (.019993 - .000101 * t) * sin(2*M) + .000289 * sin(3*M);
    const node = (125.04 - 1934.136 * t) * rad;
    const longitude = L + (center - .00569 - .00478 * sin(node)) * rad;
    const tilt = (23.439291 - .0130042 * t + .00256 * cos(node)) * rad;
    const y = tan(tilt / 2) ** 2;
    const equation = y * sin(2*L) - 2*e * sin(M) + 4*e*y * sin(M) * cos(2*L)
      - .5*y*y * sin(4*L) - 1.25*e*e * sin(2*M);
    return {lat:asin(sin(tilt) * sin(longitude)) / rad,
      lon:wrap(180 - (ms % cycle) / cycle * 360 - equation / rad)};
  }

  function altitude(ms, {lat, lon}) {
    const sun = subsolar(ms);
    const dot = sin(lat * rad) * sin(sun.lat * rad)
      + cos(lat * rad) * cos(sun.lat * rad) * cos((lon - sun.lon) * rad);
    return asin(Math.min(1, Math.max(-1, dot))) / rad;
  }

  // Find the first instant on the other side of a calendar or visibility change.
  function boundary(a, b, firstSide) {
    while (b - a > 1) {
      const middle = Math.floor((a + b) / 2);
      if (firstSide(middle)) a = middle;
      else b = middle;
    }
    return b;
  }

  let cached;
  function day(ms, location) {
    const {lat, lon, zone} = location;
    if (cached && cached.lat === lat && cached.lon === lon && cached.zone === zone
        && ms >= cached.events.start && ms < cached.events.end) return cached.events;
    // Search by date in the chosen zone, including short and long DST days.
    ms = Math.floor(ms);
    const format = new Intl.DateTimeFormat("en-US", {timeZone:zone}).format;
    const date = format(ms);
    const start = boundary(ms - 1.5 * cycle, ms, t => format(t) !== date);
    const end = boundary(ms, ms + 1.5 * cycle, t => format(t) === date);
    let noon = (start + end) / 2;
    for (let i = 0; i < 3; i++) noon += wrap(subsolar(noon).lon - lon) * cycle / 360;
    noon = Math.round(noon);

    // Upper limb at the horizon, accounting for typical atmospheric refraction.
    // Include solar midnight because a high-latitude sunset can follow midnight.
    const visible = t => altitude(t, location) >= -.833;
    let rise = null, set = null, a = start;
    for (const b of [noon - cycle / 2, noon, noon + cycle / 2, end]) {
      if (b <= a || b > end) continue;
      if (visible(a) !== visible(b)) {
        if (visible(a)) set = boundary(a, b, visible);
        else rise = boundary(a, b, t => !visible(t));
      }
      a = b;
    }
    const events = {start, end, rise, set, noon};
    cached = {lat, lon, zone, events};
    return events;
  }

  return {cities, subsolar, altitude, day};
})();

// Simplified Natural Earth 1:110m land v4.1.0 (public domain), equirectangular 720 × 360.
// https://naturalearth.s3.amazonaws.com/110m_physical/ne_110m_land.zip
const bannerLand =
  'M241 340l-1 2-9 0-4-1 9 0 3-2Z' +
  'M42 339l-4 0-5-2 5 0Z' +
  'M270 336l2 1 1 3-14 2-7-1 6-2 5-3Z' +
  'M123 327l-3 1-5-1Z' +
  'M109 327l3 1-7-1Z' +
  'M166 324l2 1-10 0-3-1Z' +
  'M223 322l-1 2-4 1-3 0 1-1-4 1-2-2 6-1 1-3 2-1Z' +
  'M243 308l-7 2-1 1 1 1-3 1-4 3 5 2 2 3 2 6-7 4-12 2-13 0 7 3-9 1 0 1 5 3 32 4 3 1 16-3 14 1 4-1 25-2-2-2-12 0-1-2 14-4 23-3 4-1 0-1-2 0 2-2 6-1 4-2 6 0 1-1 5 1 8-1 1 1 15-3 4 0 3 2 5-2 3 1 9-1 6 1 9 0 10-2 4-2 9 3 32-8 4 0 10 4 5-1 10 1 1 2-3 3 2 0-2 3 4 1 2-1 6-4 7-1 3-2 8-3 8 0 2-2 3 2 13 1 7-1 7-3 6 3 15-2 4 1 9 2 6-2 12 1 12-2 0-1 5 3 16 0 2 2 5 1 7 1 4-1 14 4 12 1 7 1-3 4-7 2-5 3 0 2 2 2 5 2-10 0-4 4 19 6 21 1 0 11-720 0 0-11 2-1 9 1 9-1 24 3 19 0 11-1 0-1-21-2 1-3-8-2 13 1 8-2-6-2-12-1-5-2-1-2 14 1 11-2 0-2 22-2 28 0 14-2 3 2 2 0 8 1 14 1 1-1-5-2-2-3 14 2 13 0 2-2 15 3 2-2 11 2 15-3 0-2-2-4 2-3 0-1 9-6 9-2 3 0Z' +
  'M225 288l5 1-1 1-3 0-2 1-2 0-7-2-4-3 7 2 3-3 2 0Z' +
  'M243 282l2 1-1 1-5 1-1-1Z' +
  'M501 279l-4 1 1-3 3 1Z' +
  'M651 262l6 0-1 4-4 1-3-5 0-1Z' +
  'M706 262l2 1-3 4 1 1-3 0-2 4-2 1-6-1 1-2 7-4 3-4 2-1Z' +
  'M709 252l2 2 0-1 3 3 3-1-1 3-2 0-2 5-3 0 1-2 0-1-2-1 1-1 0-3-4-6 4 2Z' +
  'M694 224l-3-1-3-3Z' +
  'M717 215l0 1-2 0 0-1Z' +
  'M719 214l-2-1 3-1Z' +
  'M696 213l-1 0-1-1Z' +
  'M695 211l-1 0-1-2Z' +
  'M460 207l1 4-2 0 1 3-6 16-3 1-3-1-1-6 2-4-1-5 1-3 4 0 2-3 3-5Z' +
  'M647 208l1 1 1-1 2 2 2 8 5 3 1 4 2 0 1 2 4 5 1 4-1 7-5 8-1 4-7 3-3-1 0-1-3 2-6-2-2-4-3-1 0-2-2 2 2-5-4 4-2-1-1-4-6-2-11 1-4 2-1 2-7 0-4 2-6-2 1-1 0-4-4-11 1 1-1-4 1-5 0 1 5-4 9-2 4-6 1 2 1-1-1-1 2 0 2-5 3 0 3 2 2 0 0-1 2-4 4-1-1-1 1-1 6 2 2 0 1 1-2 2-1 3 9 5 3-2 0-8 2-4Z' +
  'M685 202l-2 0 0-2Z' +
  'M601 200l-3-1 2 0Z' +
  'M682 200l-2 0-1-2Z' +
  'M683 199l0 1-1-2-1-1 1 0Z' +
  'M609 200l-2 0 3-3 5 0Z' +
  'M596 196l2 1-5 1Z' +
  'M606 196l0 1-6 1 1-2Z' +
  'M680 197l-4-2 2 0Z' +
  'M674 194l-1 0 0-1Z' +
  'M577 194l4 0 1-1 9 4-2 1-18-4 1-2Z' +
  'M629 192l-1 2 1-3Z' +
  'M672 194l-2-1-1-3Z' +
  'M664 191l-4 2-3-2 3-1 0 1 2 0 1-1 0-2 2 1Z' +
  'M614 187l0 1-2-2Z' +
  'M621 186l1 2-6-1 0-1Z' +
  'M666 189l0 1-1-2-4-3 3 1Z' +
  'M628 182l1 4 2 1 2-2 4-2 12 5 3 3 3 1 1 1-2 0 0 2 7 6-5-1-4-4-3-1-2 1 0 2-2 1-7-3-3 1 2-2-1-4-9-4-1 1-2-2 3-2-3 0-3-2 4-1Z' +
  'M610 177l-3 3-7 0 0 1 2 2 5-2-4 3 3 7-2 0 1-2-2 0-1-4-1 1 0 5-2 0 0-4-1-1 2-7 2-2 4 1Z' +
  'M617 178l-1 4-1-4 1-2Z' +
  'M572 192l-3 0-4-4-8-12-6-7 4 1 6 6 2 0 5 4-1 1 5 5Z' +
  'M596 176l2 2-2 0-1 4-2 1-1 5 0-1-2 1-3-2-3 1-1-1-3 0 0-3-2-2 0-4 1-1 3 0 1-1 3-1 7-8 5 3-3 5Z' +
  'M613 163l0 3-1 1 0-2-1 1 0 3-3-1 0-3-1-1-3 2 3-3 1 1 3-2 0-2 1 1Z' +
  'M522 168l-1 0-1-2 0-6 4 5Z' +
  'M238 160l-2 0 2-2Z' +
  'M608 159l-2 3-1-1 1-3 1 0 0 1 1-1Z' +
  'M597 161l-3 2 5-6 0 2Z' +
  'M604 156l2 1-2 2Z' +
  'M611 156l1 2-2-1 1 2-1 1-1-3 1-1-1-1Z' +
  'M603 154l0 2-2-3Z' +
  'M604 143l1 3-2 2 0 3 5 1 0 3-2-2-1 1-1-2-3 0 1-1-2-1 0-3 1 1 0-5Z' +
  'M229 144l-3 0 0-1Z' +
  'M203 144l3-1 2 1Z' +
  'M215 140l5 1 3 2 0 1-4-1-2 2-2-1-4-1 4 0-2-2Z' +
  'M581 143l-2 1-2-1 0-2 5-1Z' +
  'M49 142l-1 0 0-3 2 2Z' +
  'M48 139l-1 0 0-1Z' +
  'M201 134l11 5-8 1 2-1-3-2-7-2-6 1 5-2Z' +
  'M205 132l-2-1 1-1Z' +
  'M601 136l-1-3 3-4 1 1Z' +
  'M204 127l-2 0 0-1 2 0Z' +
  'M206 127l0 1-2-2Z' +
  'M629 112l-1 2 0-1-2 2-1-1 1-2Z' +
  'M429 109l-3 2-1-1Z' +
  'M407 109l6 0-4 1Z' +
  'M391 104l-1 3-5-2 0-1Z' +
  'M378 98l2 1-1 3-1 0-2-4Z' +
  'M642 106l-1 4-7 1-2 2-2-1 0-1-8 1 2 2-1 3-2 1-1-1 1-2-2-2 6-4 6 0 2-4 2 1 4-2 1-3 0-2 3-2 1 5-2 2Z' +
  'M379 96l-1 1-1-2 2-1Z' +
  'M648 92l3-1 0 2-3 1-2 2-3-1-1 2-2 0 0-2 1-2 2 0 1-4Z' +
  'M233 87l3 0-2 1-3-1 1-1Z' +
  'M236 82l-3-1-2-1 3 1 2 0Z' +
  'M113 83l-4-1-5-2-1-2 5 1Z' +
  'M248 79l-2 1 3 0-1 1 5 1-1 1 2 0 1 2-1 2-2-1 0-2-3 2-1 0 1-1-8 0 1-2 3-4 4-2Z' +
  'M97 72l-1 2 2 2-4-3 0-1Z' +
  'M647 79l2 3-3-1-1 3 2 2 0 2-2-1-1 1 0-10-1-2 0-3 2-1-1 0 1-1Z' +
  'M346 75l-6 1 2-2-1-2 6-2 2 1Z' +
  'M385 69l-1 1-2-2 3 0Z' +
  'M52 67l-1-2 3-1 2 1Z' +
  'M354 63l-2 2 4 0-2 3 2 0 5 6 2 1-1 1 1 1-13 3-2 0 5-3-4-1 3-1-2-1 1-1 3 0 0-1-4-2 0-2-1 1-1-3 2-3Z' +
  'M29 60l-4 0 4-1Z' +
  'M201 56l0 1-2-1Z' +
  'M196 55l-2 1-2-1 1-1Z' +
  'M17 52l6 1-2 1-4-1Z' +
  'M190 49l10 4-2 0-4-1-5 2-1-1-2 0 1-1 1-3Z' +
  'M331 47l0 1 2 2-10 3-9-1 2-1-4-1 4-1-5 0 2-2 3 0 3 2 3-2Z' +
  'M208 46l-2 0 0-2 4 0Z' +
  'M10 47l1 0 0-1 5 0 4 2-5 1-1 2-6-2-5 0 0-1-3 0 1 1-1 1 0-8 10 4Z' +
  'M169 42l-2 0-7-1 4-1Z' +
  'M720 38l-3 0 3-1Z' +
  'M3 38l-3 0 0-1 5 0Z' +
  'M179 41l0 2 3-2 2 2-1 1 2 2 4-4 0-2 6 1 2 1-1 2 1 1-4 2-5 0-3 3-5 2-2 2-4 2-2 2-1 4 3 0 1 4 3-1 12 4 5 1 1 3 4 5 3-3-3-4 4-1 3-3-2-3-2-2 2-2-1-5 8 0 5 3 4 0 0 4 4 2 3-2 3-3 6 7-1 1 9 4 1 1 2 1 1 3-9 4-13 0-9 6 5-3 7-1 2 1-2 1 1 4 6 0 2-2 1 2-11 5-1 0 0-2 3-2-5 1-7 4-1 1 2 2-7 1-1 0-2 4-1-1 1 2-2 3 1-2-2-2 0 2 2 5-12 8 3 9-1 4-2-2-3-6-2-2-2 1-3-2-5 0-1 1 1 1-2 1-8-1-5 2-2 2 1 3-2 7 3 6 4 3 5-1 2-2 1-3 7-1 0 1-2 5-1 0 0 4-1 1 8 0 3 1-1 9 4 4 1 0 4-1 5 2 3-2 1-3 3 0 3-3 2 1-2 1 1 5 1-2-1-2 3-1 0-1 4 3 4 0 2 1 1-1 4 0 0 1 3 1 1 2 3 1 4 4 6 0 5 4 2 4 1 1-1 3 4 0 0 2 1-1 6 2 1 2 9 1 6 4 3 0 2 5-1 3-7 8-2 10-3 8-2 2-5 1-6 3-2 2-1 5-10 12-4 1-5-2 0 1 3 2 0 3-1 2-3 1-7 1 1 3-1 1-5 0 0 2 2 0 1 1-3 2-1 3-4 1 0 2 4 1-1 2-6 5 2 4-6 1 0 2-8-3-1-8 3-3-3-1 2-1 0-4 3 1 1-4-2-1 0 3-2-1 3-7-1-5 1 0 3-9 0-7 1-3 2-15-1-3-2-2-9-6-8-15-2-2 0-1-1-2 3-4-2-1 0-2 2-4 2-1 1-2 3-3-2-9-3-1-2 2 1 1-2 1 0-2-5-1-3-3 0 1-1-1 0-2-4-4 0-1-7-1-7-4-4 1-14-6-4-3 0-3-1-3-12-12-2-4-4-2 1 4 10 14-1 0-4-3-1-3-5-3 2-2-3-2-4-7-2-2-4-1-8-12 0-5 1-5-1-5 3 0 1 2-1-4-9-4-1-3-2-1-1-1-5-4-4-5-5 0-7-3-14-3-2 1 0 1-7 2 0-3 2-1 0-1-7 4 1 1-1 2-9 4-13 3 15-6 1-3-4 1-3-1-3 1 0-2-4-1-4-3 3-3 7-2-1-1 1-1-8 1-6-2 7-2 2 0-1 1 5 0-11-5 8-2 2-2 11-2 4 2 22 1 14 2 13-2 2 0 2-1 4 2 3-1 0 1 6-1 15 3-3 1 11 0 2 1 2-1-2-1 2 0 4-1 9 3 6-1 0-1 2 0 3 1 0 1 1-1 2 0 1-2-5-2 0-2 3-2 4 1 3 3-2 1Z' +
  'M132 34l-1 1 4-1 3 1 2-1 4 3 1-1-2-2 4 0 2 1 2 3 7 2 0 1-3 0 1 1-8 0-15 1-8-3 10-1-11 0-1-1 5-1-7 0 3-2Z' +
  'M151 33l-2 1-3-1Z' +
  'M207 34l-6 1-3-2 1-1 5 1Z' +
  'M187 34l1 1 2-2 5-1 4 3 0 1 5-1 8 1 0 1 4 0 6 2 4 3-4 1 14 3-4 4-5-3-3 0 0 2 5 2 2 2-1 2-8-2 6 3-10-2-8-3-5 1-2-1 1-2 8 0-1-1 4-3-1 0-8-3 2 0-6-2-12 0-7-1-2-1-1 0 0-2 1-2 7-2Z' +
  'M159 32l6 0 1 1-2 1 3 1 0 2-6 0-6-2 4 0-2-2Z' +
  'M647 34l-7-1 4-1Z' +
  'M174 34l-3 2-2 0-1-3 3-1 8 0Z' +
  'M119 37l-5 1-6-2 4-3-2-2 15 1 4 1-7 2Z' +
  'M661 30l-2 1-7-1Z' +
  'M173 30l-1 1-6-1 4-1Z' +
  'M650 29l-1 1-11 1-4-2 1-1 3 0Z' +
  'M165 27l-1 3-9-1 0-2Z' +
  'M144 28l4 0 1 1-2 1-11 1-4 0 4-1-11 0 4-3 13 2-3-2 2-1Z' +
  'M475 39l-8-1-4-1 0-1 6-3-2 0 5-2-1-1 11-3 14-1 2 1-21 4-6 4 0 2Z' +
  'M177 26l5 3 16 0 2 1-4 1-16 0-5-1-1-2-2-1-6-1Z' +
  'M128 25l-2 2-12 1 8-3Z' +
  'M574 26l0 1 8 0 6 1 0 1-9 3 7 0 1 1 4-1 15 2 1-1 7 0 3 1 1 1-1 1 6 2 2-2 3 1 12 0-2-2 3-1 18 2 7 2 12 0 2 1-1 2 17 0 3 2 3-1-2-1 1-1 10 0 9 2 0 8-5 1 4 3-1 1-3 0-8 2-6 3-3-1-5 1-6 0-3 4 2 1 0 3-2 0-1 1 1 1-3 1-1 3-3 0-1 2-2 2-3-9 1-3 2-2 3 0 10-6 2-3-2 0-2 2-5 2-1-3-6 1-5 3 2 2-7 0 0-1-3 0-3 1-13 0-14 9 3 0 3 1 4 0 3 2 0 2-2 2-1 5-10 10-3 1-2-1-5 3-1 2-4 2 0 2 4 4-1 4-5 1-1-4 2-1-2-1-3-1 2-3-2-1-7 2 2-3-1-1-5 3-2 1-1 1 3 2 1 1 3-2 3 1 0 1-3 1-4 3 2 1 4 6 0 1-1 1 1 1-1 4-1 0-5 7-5 3-10 3-1 2-1 0 0-2-3 0-5 3-1 2 7 7 1 4-1 4-8 6 0-3-3-1-2-3-3-1 0-2-2 0-2 9 2 0 1 3 5 4 2 8-1 1-4-4-3-7-3-4 0 1 1-7-4-11-3 3-3-1 1-4-6-10-2 0 0 2-7 1-1 3-3 1-6 6-3 1-1 11-5 5-2-2-6-14-2-11-4 1-3-2 1-1 0-1-4-2-2-3-10 1-8-1-2-3-4 1-6-3-3-4-4 0 6 10 0-2 1 0 1 4 4 0 5-5 1 5 3 1 3 2-4 5-1 2-4 4-6 1-1 2-7 3-10 3-2-9-7-9-1-4-2-2-5-7-1 0 1-3-2 4-3-5 6 12 0 2 3 2 1 7 2 1 2 4 8 7-2 2 4 2 13-3 0 3-7 13-14 13-3 4 0 4 1 1-1 3 3 5 1 7-3 4-4 2-5 5 1 7-6 4 1 1-2 6-8 8-4 2-7 0-6 2-2-2-1-5-6-9-1-10-5-8 0-4 3-8 0-3-3-11-6-8 2-8-1-1-2-3-5 1-3-4-5 1-8 3-5-1-6 1-3-1-7-5-5-7-3-2 0-3-2-2 2-3 1-4-2-8 5-9 10-7-1-2 1-3 5-3 2-4 8 2 7-3 16-2 1 1 0 1 2-1-1 1 1 2-1 3 9 3 1 2 7 2 2-1 0-2 3-2 15 4 4-1 2 1 4 0 1-1 3-6 0-4-7 1-2-1-4 1-4-1-2-3 1-2-2-1 3-2 3 0 0-1 4 0 5-2 3 0 7 2 4 0 2-2 0-1-10-5 3-2-1-1 3-2-8 2 0 2 3 0 0 1-5 1-1 0 0-1-2-1 2-1-6-1-2 3-1 0-3 5 3 3-5 2-1-2-2 0-3 1 2 1-1 0-3-1 3 6-2-1 0 3-1 0-2-1-4-7 0-2-7-4-2-3-2 0 0-1-3 0 0 3 5 4 2 0 0 1 5 3-3-1-1 1 1 1 0 1-2 2-1 0 1-2-1-2-7-3-3-3-1-2-2-1-5 3-7 0 0 2-4 2-3 3 1 2-4 4-5 0-2 1-2-2-5 0 0-3-1 0 1-5-1-4 3-1 12 0 1-1 1-4-4-3-3-1 0-1 6 0-1-3 2 1 5-1 0-2 5-1 1-3 7-1 2-1-2-3 1-3 4-1 0 1 1 1-3 2 1 2 2 1 3-1 3 1 7-2 4 1 4-1-1-4 1-1 2-1 3 2 1-3-2 0 0-1 9-1 2-1-2-1-10 1-3-1-1-4 1-1 8-4-3-2-4 1-2 1 1 1-7 4-2 2 4 3-2 2-2 1-2 5-3 0-1 1-2 0-5-8-4 2-3 1-3-1-1-7 11-5 9-7 8-4 8 0 3-2 7 0 7 1-3 1 2 1 2-1 9 2 9 3 0 1-5 2-11-1 4 1 0 3 4 1-1-2 1 0 5 1 2-1-1-1 4-2 4 1 1-2-2-1 1-1-1-1 6 0 1 2-3 0 0 1 2 1 14-5 2 0-2 2 11-2 2 1 2-1-2-1 1-1 16 4 1-1-4-2 1-1-2-2 5-4 7 0 1 2-2 1 2 2-1 3 2 1-4 4 2 1 5-4-1-1 1-1-2 0-1-1 2-2-3-2 4-1-1-2 2 1 0 2 2 1-1-2 3-1 8 1-2-1 0-2 13-1-2-1 2-1 28-3 2-2 8 0-3 1Z' +
  'M458 97l3 2-2 1-1 2 0 3 4 1 6 0 0-4-2-1 1-1-2 0 1-2 3 0-2-2-1 0 0 2-1-4-2 0-2-3 2 0 0-1 3-1 0-3-4 0-4 1-5 4Z' +
  'M168 25l-1-1 4 0 2 1Z' +
  'M140 25l-7 0 7-1Z' +
  'M409 24l-8 1 2-1-1-1 4 0Z' +
  'M141 23l-6 0 2-1Z' +
  'M168 24l-4 0-1-2 6 1Z' +
  'M160 23l1 1-11-1 2 0-3-2Z' +
  'M570 23l-11 1 5-3 7 2Z' +
  'M397 21l6 1-5 1-4 3-2 0-4-1 1 0-7-3-1-1Z' +
  'M411 19l4 1-9 1-11-2Z' +
  'M462 19l-7 1-2 0 1-1Z' +
  'M560 22l-10 0-8-3 10-2 8 3Z' +
  'M186 21l2 0-10 3-4-1-2-1 2-1-4 0-3-1 4-2 4-1 9 2Z' +
  'M223 14l13 1-11 2 4 0-11 3-12 1 3 1-1 0 1 1-9 3 4 0-5 2-18-1 0-1 3 0-1-2 7 1-6-2 6-2-4-2-1 0-8-3 12-1 5 0 1-1Z' +
  'M306 13l12 2-22 1 20 1-2 1 14-2 8 1-16 3 5 0-4 2 0 3 2 1-6 1 3 1 1 2-2 0 2 1-4 1 2 0-1 1-5 0 2 3-5-1 6 2 0 2-3 0-4-2 1 1-3 2 8 0-10 3-9 1-4 3-12 2-2 4-4 2 1 1-2 4-10-2-6-5-2-3-2-2 0-2-1 0 2-3 3 0 1-3-5 1-2 0 0-3 6 1-9-2 3-2-8-6-6-1-14 0-6-2 9-1-13-1 16-3 0-1-5 0 12-3-1-1 19 0 5-1 12 2-5-1 0-1 17-2Z';

// The map and curve share the same solar model and apparent horizon.
const skyCharts = (() => {
  const curves = new WeakMap(), tau = 2 * Math.PI, horizon = -.833;
  const rad = Math.PI / 180;
  let globe, shade, pixels;
  const latSin = Float64Array.from({length:180}, (_, i) => Math.sin((89.5 - i) * rad));
  const latCos = latSin.map(s => Math.sqrt(1 - s * s));
  const meridians = new Float64Array(360);

  function layer(w, h) {
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    return canvas.getContext("2d");
  }

  function dot(g, x, y, radius, color) {
    g.fillStyle = color;
    g.beginPath();
    g.arc(x, y, radius, 0, tau);
    g.fill();
  }

  function map(canvas, ms, city) {
    if (!globe) {
      globe = layer(720, 360);
      const ocean = globe.createLinearGradient(0, 0, 0, 360);
      ocean.addColorStop(0, "#205378");
      ocean.addColorStop(.48, "#2782a7");
      ocean.addColorStop(1, "#194566");
      globe.fillStyle = ocean;
      globe.fillRect(0, 0, 720, 360);
      globe.fillStyle = "#83c5d8";
      globe.fill(new Path2D(bannerLand));
      shade = layer(360, 180);
      pixels = shade.createImageData(360, 180);
    }
    // The dot product gives sin(altitude) on a one-degree grid. This works
    // through the date line, equinoxes and polar night without special cases.
    const sun = bannerSun.subsolar(ms);
    const tilt = Math.sin(sun.lat * rad), side = Math.cos(sun.lat * rad);
    const threshold = Math.sin(horizon * rad);
    for (let x = 0; x < 360; x++) meridians[x] = side * Math.cos((x - 179.5 - sun.lon) * rad);
    const rgba = pixels.data;
    for (let y = 0, p = 0; y < 180; y++) {
      const base = tilt * latSin[y] - threshold, scale = latCos[y];
      for (let x = 0; x < 360; x++) {
        const light = base + scale * meridians[x];
        const shade = Math.min(1, Math.max(0, .5 - light * 3.6));
        rgba[p++] = 5;
        rgba[p++] = 15;
        rgba[p++] = 45;
        rgba[p++] = 199 * shade * shade * (3 - 2 * shade);
      }
    }
    shade.putImageData(pixels, 0, 0);
    const g = canvas.getContext("2d");
    g.save();
    g.scale(canvas.width / 720, canvas.height / 360);
    g.drawImage(globe.canvas, 0, 0);
    g.drawImage(shade.canvas, 0, 0, 720, 360);
    for (const place of bannerSun.cities) {
      if (place.id === city.id) continue;
      const x = 360 + place.lon * 2, y = 180 - place.lat * 2;
      dot(g, x, y, 5.3, "#061533ab");
      dot(g, x, y, 3.3, "#e0f5ff");
    }
    const x = 360 + city.lon * 2, y = 180 - city.lat * 2;
    dot(g, x, y, 17, "#ffbc5955");
    dot(g, x, y, 10, "#fff7dc");
    dot(g, x, y, 6.6, "#ff9944");
    g.restore();
  }

  function curve(w, h, city, day) {
    const g = layer(w, h), unit = w / 380, span = day.end - day.start;
    const height = t => Math.sin(bannerSun.altitude(t, city) * rad);
    const samples = Array.from({length:145}, (_, i) => height(day.start + span * i / 144));
    const floor = Math.min(0, ...samples), ceiling = Math.max(0, ...samples);
    const y = value => h * (.90 - .79 * (value - floor) / (ceiling - floor));
    const limit = y(Math.sin(horizon * rad));
    g.lineWidth = unit;
    g.strokeStyle = "#c2e3ff35";
    g.setLineDash([3 * unit, 3 * unit]);
    g.beginPath();
    for (const x of [.25, .5, .75]) {
      g.moveTo(w * x, 0);
      g.lineTo(w * x, h);
    }
    g.moveTo(0, limit);
    g.lineTo(w, limit);
    g.stroke();
    g.setLineDash([]);
    const line = new Path2D();
    samples.forEach((value, i) => line.lineTo(w * i / 144, y(value)));
    g.strokeStyle = "#86b5dfcc";
    g.lineWidth = unit * 2.6;
    g.lineJoin = "round";
    g.stroke(line);
    g.beginPath();
    g.rect(0, 0, w, limit);
    g.clip();
    const daylight = g.createLinearGradient(0, 0, w, 0);
    daylight.addColorStop(.22, "#55bfff");
    daylight.addColorStop(.5, "#fff2bf");
    daylight.addColorStop(.78, "#ff8741");
    g.strokeStyle = daylight;
    g.lineWidth = unit * 4;
    g.stroke(line);
    return {day, city, frame:g.canvas, at:t => y(height(t))};
  }

  function graph(canvas, ms, city, day) {
    const {width:w, height:h} = canvas;
    let cached = curves.get(canvas);
    if (!cached || cached.day.start !== day.start || cached.city !== city ||
        cached.frame.width !== w || cached.frame.height !== h) {
      cached = curve(w, h, city, day);
      curves.set(canvas, cached);
    }
    const g = canvas.getContext("2d"), r = w / 380;
    g.clearRect(0, 0, w, h);
    g.drawImage(cached.frame, 0, 0);
    const x = w * (ms - day.start) / (day.end - day.start), y = cached.at(ms);
    const lit = bannerSun.altitude(ms, city) >= horizon;
    g.fillStyle = "#eff9ff92";
    g.fillRect(x - r / 2, 0, r, h);
    dot(g, x, y, 13 * r, lit ? "#ffba526b" : "#68beff59");
    dot(g, x, y, 6.6 * r, lit ? "#fff2c2" : "#ebfaff");
  }

  return {map, graph};
})();

// Scene coordinates are normalized to 500 × 250. Keep the artwork stationary
// and animate lights, reflected highlights and particles in its own landscape.
const skyPaint = (() => {
  const scenes = {
    woodland:       ["moonlit-woodland", 367, 53,  .86],
    redrock:        ["redrock-dusk",     247, 93,  .36],
    "aurora-fjord": ["aurora-fjord",     303, 51,  .90],
    "cloud-harbor": ["cloud-harbor",     376, 56,  .05],
    "ember-coast":  ["ember-coast",      305, 105, .25],
    "jade-falls":   ["jade-falls",       322,  5,  .28],
    starfall:       ["starfall",         338, 72,  .93],
    "lantern-bend": ["lantern-bend",     222, 83,  .63]
  };
  const {sin,cos,PI} = Math;
  const tau = PI*2;
  const clamp = v => Math.min(1, Math.max(0,v));
  const rand = i => (Math.sin(i*468.92+13.33)*41311.73 % 1 + 1) % 1;
  const points = Array.from({length:100}, (_,i)=>[rand(i),rand(i+114),rand(i+223)]);
  let key, source, layers;

  function glow(ctx, x, y, size, rgb, alpha, aspect = 1) {
    if (alpha <= .002) return;
    ctx.save();
    ctx.translate(x,y);
    ctx.scale(1,aspect);
    const fill = ctx.createRadialGradient(0,0,0,0,0,size);
    for (const [stop,power] of [[0,1],[.25,.48],[1,0]])
      fill.addColorStop(stop, 'rgba('+rgb+','+clamp(alpha*power)+')');
    ctx.fillStyle = fill;
    ctx.fillRect(-size,-size,size*2,size*2);
    ctx.restore();
  }

  function prepare(name, refresh) {
    if (key === name) return;
    key = name;
    layers = null;
    if (name === "none") return;
    const [file,x,y,darkness] = scenes[name];
    const image = source = new Image();
    image.onload = () => {
      if (image !== source || name !== key) return;
      // Cache three exposures, including a cool night with luminous windows.
      // During playback the browser only needs to blend these textures.
      layers = ["day","gold","night"].map(phase => {
        const layer = document.createElement("canvas");
        layer.width = 1400; layer.height = 700;
        const c = layer.getContext("2d");
        c.scale(2.8,2.8);
        c.drawImage(image,0,0,500,250);
        const tint = (op, color, strength) => {
          c.globalCompositeOperation = op;
          c.globalAlpha = strength;
          c.fillStyle = color;
          c.fillRect(0,0,500,250);
          c.globalAlpha = 1;
        };
        if (phase === "night") {
          tint("multiply","#203960",.91-darkness*.62);
          tint("soft-light","#324692",.64);
          tint("screen","#102964",.18);
        } else if (phase === "gold") {
          tint("multiply","#d48094",.4);
          tint("screen","#ff9b5f",.12);
          tint("overlay","#ffb359",.48);
        } else {
          // Give the shadows a little air without pushing bright paint to white.
          tint("screen","#91ceff",.025+darkness*.12);
          tint("overlay","#96cbf7",.04+darkness*.14);
          tint("soft-light","#ffedb3",.15);
          tint("source-over","#738394",.105+darkness*.105);
        }
        c.globalCompositeOperation = "screen";
        if (phase === "gold") glow(c,x,y,171,"255,129,48",.6,.73);
        if (phase === "day") glow(c,x,y-37,145,"255,246,193",.12);
        return layer;
      });
      refresh();
    };
    image.src = "/"+file+".jpg";
  }

  const amber = "255,154,65", gold = "255,223,128";
  function lantern(c,x,y,size,intensity) {
    glow(c,x,y,size,amber,.78*intensity);
    glow(c,x,y,size*.33,gold,intensity);
  }

  function reflection(c, t, x,y,width,depth,light) {
    for (const [u,v,w] of points.slice(0,38)) {
      const p = sin(1.5*t+v*27), r = sin(t*2.5 + u*36);
      const a = light*(.5+.45*r);
      c.fillStyle = "rgba(255,195,114,"+a+")";
      c.fillRect(x+(u-.5)*width*(.6+v)+p*3, y+v*depth+p*.65, (2+w*6)*(.7+.33*r),.45+w*.5);
    }
  }

  function sky(c, name, t, night) {
    for (const [u,v,w] of points) {
      const x = 85+415*u;
      const limit = name==="starfall" ? 114 : name==="redrock" ? 104-95*u : 62;
      if (name==="cloud-harbor" && x>268 && x<400) continue;
      const a = (.6+.38*sin(1.5*t+90*u))*night;
      c.fillStyle = "rgba(214,235,255,"+a+")";
      c.beginPath(); c.arc(x,v*limit,w*.72+.16,0,tau); c.fill();
    }
  }

  function effects(c,name,t,night,warm,moving) {
    const [_,x,y] = scenes[name];
    const light = .22+night*.78, flicker = .92+.06*sin(t*2.5)+.02*cos(t*4);
    c.globalCompositeOperation = "screen";
    glow(c,x,y,56+4*sin(t*.82),gold,(.08+.5*warm)*(1-night));
    if (night>.01 && !["woodland","jade-falls","lantern-bend"].includes(name)) sky(c,name,t,night);
    if (name==="woodland" || name==="redrock") {
      // Slow fireflies in the shade or wind-blown grains over the trail.
      const wood = name==="woodland";
      for (const [u,v,w] of points.slice(0,wood?39:65)) {
        const px = wood ? 206+u*272+sin(t*.62+v*28)*9 : 500-((u*500+t*(9+11*w))%500);
        const py = (wood?89:126)+v*100+8*sin(t*.47+w*36);
        const a = (.48+.47*sin(t*1.6+u*122))*(wood ? .42+night*.58 : .6);
        glow(c,px,py,4+2*w,gold,.42*a);
        c.fillStyle="rgba(255,237,156,"+a+")";
        c.beginPath(); c.arc(px,py,.5+w*.82,0,tau); c.fill();
      }
      if (!wood) for (const cx of [410,424,463]) lantern(c,cx,125,14,light*flicker);
    } else if (name==="lantern-bend") {
      for (const [cx,cy] of [[451,80],[399,107],[363,115],[315,125],[287,128]])
        lantern(c,cx,cy,20,light*flicker);
      reflection(c,t*.76,345,185,85,46,.38*light);
      if (!moving) return; // Leave only the petals in the painting when still.
      c.globalCompositeOperation = "source-over";
      for (const [u,v,w] of points.slice(0,14)) {
        const p = (u+t*(.022+.021*w))%1;
        const px = 282+v*230-94*p+sin(1.6*t+u*61)*5+sin(p*9+w*6)*11;
        const py = 8+214*p;
        c.fillStyle="rgba(255,194,213,"+(.60*sin(PI*p)**.75)+")";
        c.beginPath();c.ellipse(px,py,.85+1.15*w,.38+.44*Math.abs(cos(t*1.5+u*6)),t*.9+w*9,0,tau);c.fill();
      }
    } else if (name==="jade-falls") {
      lantern(c,403,93,25,light*flicker);
      for (const [x1,y1,x2,y2,width] of [[369,1,354,103,10],[316,52,308,101,6],[360,131,357,151,12],
          [306,164,300,181,19],[330,181,317,197,23],[286,187,270,203,21]]) {
        for (const [u,v,w] of points.slice(0,14)) {
          const p=(u+t*78/(y2-y1)*(.38+w*.25))%1, dx=(v-.5)*width;
          c.strokeStyle="rgba(184,244,255,"+(.17*sin(PI*p))+")";
          c.lineWidth=.45+w*.48;
          const fall=q=>[x1+dx+(x2-x1)*q,y1+(y2-y1)*q*q];
          c.beginPath(); c.moveTo(...fall(p)); c.lineTo(...fall(Math.min(1,p+.075))); c.stroke();
        }
        glow(c,x2,y2,width*1.5,"151,253,243",.18+.045*sin(2*t+x2),.33);
      }
    } else if (name==="ember-coast") {
      // Lighthouse rotates in perspective. The beam narrows as it faces out to sea.
      const turn = t*.65, dx = 265*cos(turn);
      const beam = c.createLinearGradient(380,46,380+dx,66);
      beam.addColorStop(0,"rgba(255,217,145,"+.75*light+")");
      beam.addColorStop(1,"rgba(255,166,106,0)");
      c.fillStyle=beam;c.beginPath();c.moveTo(380,46);c.lineTo(380+dx,38);c.lineTo(380+dx,88);c.fill();
      lantern(c,380,46,25,light*(.8+1.5*Math.max(0,sin(turn))**14));
      reflection(c,t,290,173,61,54,.34+.53*warm);
    } else if (name==="aurora-fjord") {
      for (let i=0;i<58;i++) {
        const px=121+i*6.8;
        const py=129-px*.253+sin(i*.25+t*.54)*9+cos(i*.13-t*.3)*7;
        const a=.1*night*(.7+.27*cos(i*.18+t*.65));
        glow(c,px,py,13,"73,255,189",a,1.94);
      }
      for(const cx of [312,345,395,416]) lantern(c,cx,141,17,light*.86);
      reflection(c,t,360,151,118,44,.48*light);
    } else if (name==="starfall") {
      lantern(c,394,126,24,light*flicker);
      for (let i=0;i<2;i++) {
        const age=(t+4*i)%9;
        if(age>1.8) continue;
        const px=450-i*123-age*87, py=1+age*35;
        const streak=c.createLinearGradient(px,py,px+48,py-19);
        streak.addColorStop(0,"rgba(255,232,220,"+sin(age*PI/1.8)+")");
        streak.addColorStop(1,"rgba(177,181,255,0)");
        c.strokeStyle=streak;c.lineWidth=1.25;c.beginPath();c.moveTo(px,py);c.lineTo(px+48,py-19);c.stroke();
        glow(c,px,py,6,"255,207,245",sin(age*PI/1.8));
      }
    } else if (name==="cloud-harbor") {
      for (const [u,v,w] of points.slice(0,20)) {
        const px=(u*640+4*t)%640-70;
        glow(c,px,138+v*62+5*sin(w*25+t*.16),32+48*w,"244,234,220",.15,.22);
      }
      c.globalCompositeOperation="source-over";
      for (let i=0;i<4;i++) {
        const px = ((t*12+28+i*13)%600)-46;
        const py = 81+sin(t*.39+i*4)*7+i*4;
        const wing=2.8*cos(t*4.4+i);
        c.strokeStyle="#253558b0";c.lineWidth=.94;
        c.beginPath();c.moveTo(px-4,py-wing);c.quadraticCurveTo(px-1,py-1,px,py+1);
        c.quadraticCurveTo(px+1,py-1,px+4,py-wing);c.stroke();
      }
    }
  }

  function draw(canvas, name, elevation, seconds, refresh) {
    prepare(name,refresh);
    const w=canvas.clientWidth, h=canvas.clientHeight;
    if (!w || !h) return;
    const scale=Math.min(devicePixelRatio||1,2);
    const width=Math.round(w*scale), height=Math.round(h*scale);
    if (width!==canvas.width || height!==canvas.height) { canvas.width=width; canvas.height=height; }
    const c=canvas.getContext("2d");
    if (!c) return;
    c.setTransform(1,0,0,1,0,0);
    c.clearRect(0,0,width,height);
    const smooth = x => clamp(x)**2*(3-2*clamp(x));
    const night=1-smooth((elevation+11)/13);
    const gold=1-smooth((elevation-2)/18);
    if (name==="none") {
      if (elevation!==null) {
        glow(c,width*.73,height*.42,width*.53,"119,208,245",.12*(1-gold),.66);
        glow(c,width*.73,height*.42,width*.53,"255,152,84",.22*gold*(1-night),.66);
        glow(c,width*.73,height*.42,width*.53,"64,106,222",.2*night,.66);
      }
      return;
    }
    canvas.parentElement.toggleAttribute("data-ready",!!layers);
    if (!layers) return;
    const zoom=Math.max(width/500,height/250);
    c.save();
    // Panoramic crops keep the lighthouse lamp, sails and bridge in view.
    const focus = {"ember-coast":.18, "cloud-harbor":.31, "jade-falls":.54, woodland:.37,
      "aurora-fjord":.49, starfall:.40, "lantern-bend":.51, redrock:.43};
    c.setTransform(zoom,0,0,zoom,(width-500*zoom)*.71,(height-250*zoom)*focus[name]);
    if (elevation===null) c.drawImage(source,0,0,500,250);
    else {
      c.drawImage(layers[0],0,0,500,250);
      if (gold>0) {c.globalAlpha=gold;c.drawImage(layers[1],0,0,500,250);}
      if (night>0) {c.globalAlpha=night;c.drawImage(layers[2],0,0,500,250);}
      c.globalAlpha=1;
      effects(c,name,seconds ?? 0,night,gold*(1-night),seconds!==null);
    }
    c.restore();
  }
  return {draw};
})();

// A cycle is anchored once, so two open windows and a later launch agree.
const bannerClock = (() => {
  const defaults = {mode:"real", city:"brownsville", minutes:720, duration:120, anchor:0, motion:false};
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const speeds = [15,30,60,120,300,600,900,1800,3600,7200,14400,21600,43200,86400];
  const duration = seconds => seconds<60 ? seconds+" sec" : seconds<3600 ? seconds/60+" min" : seconds/3600+" hr";
  const clocks = new Map();
  const mod = (n,base) => (n%base+base)%base;

  function playing(settings) {
    return settings.motion && !reduce.matches && settings.mode!=="original";
  }
  function read(settings=defaults, now=Date.now()) {
    const city = bannerSun.cities.find(c=>c.id===settings.city) || bannerSun.cities[0];
    if (!clocks.has(city)) clocks.set(city, new Intl.DateTimeFormat("en-US",
      {timeZone:city.zone,hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).format);
    const clock = clocks.get(city);
    const minute = time => {
      const [h,m] = clock(time).split(":").map(Number);
      return h*60+m;
    };
    const format = time => {
      if (time===null) return "—";
      const [h,m]=clock(time).split(":");
      return (Number(h)%12||12)+":"+m+(Number(h)<12?" AM":" PM");
    };
    const day = bannerSun.day(now,city), span=day.end-day.start;
    function instant(m) {
      const first = day.start+m*60000;
      if (span===86400000) return first;
      // Earlier occurrence for repeated wall times. In a spring gap,
      // advance by the skipped hour just like the system clock.
      const correction = mod(m-minute(first)+720,1440)-720;
      const adjusted = first+correction*60000;
      return minute(adjusted)===m ? adjusted : first;
    }
    let ms=now;
    if (settings.mode==="manual") ms=instant(settings.minutes);
    if (settings.mode==="cycle") {
      const phase = (instant(settings.minutes)-day.start)/span;
      ms=playing(settings)
        ? day.start+span*mod(phase+(now-settings.anchor)/(settings.duration*1000),1)
        : instant(settings.minutes);
    }
    const altitude=bannerSun.altitude(ms,city);
    const rising=bannerSun.altitude(ms+60000,city)>altitude;
    const phase=altitude < -12 ? "Night" : altitude < -.833 ? (rising?"Dawn":"Dusk") :
      altitude < 7 ? "Golden hour" : ms<day.noon-1800000 ? "Morning" :
      ms>day.noon+1800000 ? "Afternoon" : "Solar noon";
    return {city,day,ms,altitude,phase,format,minute};
  }

  function remaining({ms,day,altitude}) {
    const lit=altitude>=-.833;
    const event=lit?day.set:day.rise;
    if (!day.rise && !day.set) return lit?"Midnight sun":"Polar night";
    if (event===null || event<=ms) return lit?"Light past midnight":"After sunset";
    const mins=Math.floor(event/60000)-Math.floor(ms/60000);
    if (!mins) return lit?"Sunset now":"Sunrise now";
    const text=(mins>=60?Math.floor(mins/60)+" hr ":"")+(mins%60?mins%60+" min":"");
    return text.trim()+(lit?" left":" to sunrise");
  }
  function setMotion(settings, motion) {
    const now = Date.now();
    const next = {...settings, motion};
    if (settings.mode==="cycle") {
      const info = read(settings,now);
      next.minutes = info.minute(info.ms);
      next.anchor = now;
    }
    if (settings.mode==="original" && motion) next.mode = "real";
    return next;
  }
  return {defaults,speeds,duration,read,remaining,reduce,playing,setMotion};
})();

// Only draw the visible banner or its preview. The simulation uses elapsed
// time, so hiding the window never causes a backlog of animation frames.
const bannerSky = (() => {
  const visible = new Set();
  const {reduce,playing} = bannerClock;
  let trial;
  let scene, settings, timer, frame, renderPanel, refreshPanel=0, elapsed=0, last=0;
  function redraw() {
    clearTimeout(timer);
    if (!frame) frame=requestAnimationFrame(tick);
  }
  const observe = new IntersectionObserver(entries=>{
    for (const entry of entries) {
      if (entry.isIntersecting && entry.target.isConnected) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    redraw();
  });
  const sizes = new ResizeObserver(redraw);
  customElements.define("banner-sky",class extends HTMLElement {
    connectedCallback() { observe.observe(this); sizes.observe(this); }
    disconnectedCallback() { observe.unobserve(this); sizes.unobserve(this); visible.delete(this); }
  });

  function tick(timestamp) {
    frame=0;
    if (!scene || document.hidden) return;
    const dialog=document.getElementById("appearance");
    const active = [...visible].filter(el=>dialog.open===dialog.contains(el) && el.clientWidth);
    // A trial runs only in the picker. It never changes the persisted selection.
    const current = trial && dialog.open ? trial : settings;
    const animation = playing(current) && scene!=="none";
    const cycle = playing(current) && current.mode==="cycle";
    if (animation && last) elapsed+=Math.min(100,timestamp-last)/1000;
    last=timestamp;
    if (!active.length && !renderPanel) return;
    const info=bannerClock.read(current);
    for (const el of active) {
      skyPaint.draw(el.firstChild,scene,current.mode==="original" ? null : info.altitude,animation ? elapsed : null,redraw);
    }
    if (renderPanel && timestamp>=refreshPanel) {
      renderPanel(info);
      refreshPanel=timestamp+(cycle ? 80 : 850);
    }
    const movingLight=cycle && current.duration<=600;
    const delay=animation || movingLight ? 23 : renderPanel ? 950 : cycle ? 1000 : 30000;
    if (current.mode==="real" || animation || cycle || renderPanel)
      timer=setTimeout(redraw,delay);
  }
  document.addEventListener("visibilitychange",redraw);
  reduce.addEventListener("change",redraw);
  return {
    layer:()=>element("banner-sky",{"aria-hidden":"true"},element("canvas",{class:"day-scene"})),
    update(value) {
      scene=value.artwork;
      settings=value.daylight || bannerClock.defaults;
      document.documentElement.toggleAttribute("data-still", !settings.motion || settings.mode==="original");
      refreshPanel=0;
      redraw();
    },
    preview(value) { trial=value; redraw(); },
    panel(callback) { renderPanel=callback; refreshPanel=0; redraw(); }
  };
})();

const bannerAppearance = (() => {
  const scenes = [
    ["woodland", "Moonlit Woodland"], ["redrock", "Redrock Dusk"],
    ["aurora-fjord", "Aurora Fjord"], ["cloud-harbor", "Cloud Harbor"], ["ember-coast", "Ember Coast"],
    ["jade-falls", "Jade Falls"], ["starfall", "Starfall"], ["lantern-bend", "Lantern Bend"],
    ["none", "Color only"],
  ];
  let selected;
  let themes = [];
  let favorites = [];
  let queued = Promise.resolve();
  let pending = 0;
  let colorTimer;

  function atom() {
    return element("span", { class: "atom-model", "aria-hidden": "true" },
      Array.from({ length: 3 }, () => element("span", { class: "atom-orbit" },
        element("span", { class: "atom-electron" }))),
      element("span", { class: "atom-nucleus" }));
  }

  function luminance(hex) {
    const rgb = hex.slice(1).match(/../g).map(part => {
      const channel = Number.parseInt(part, 16) / 255;
      return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    });
    return .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2];
  }

  // Scale each channel away from a gray of equal luminance. Always start
  // from the original color so dragging back to 100% is lossless.
  function saturate(hex, percent = 100) {
    if (percent === 100) return hex;
    const light = luminance(hex);
    const gray = 255 * (light <= .0031308 ? 12.92 * light : 1.055 * light ** (1 / 2.4) - .055);
    return "#" + hex.slice(1).match(/../g).map(part => {
      const channel = gray + (parseInt(part, 16) - gray) * percent / 100;
      return Math.max(0, Math.min(255, Math.round(channel))).toString(16).padStart(2, "0");
    }).join("");
  }

  // Scale RGB together, after saturation, to retain the hue as surfaces darken.
  function brightness(hex, factor) {
    if (factor === 1) return hex;
    return "#" + hex.slice(1).match(/../g).map(part =>
      Math.min(255, Math.round(parseInt(part, 16) * factor)).toString(16).padStart(2, "0")).join("");
  }

  function backdropFactor(percent, reference, limit) {
    if (percent <= 100) return percent / 100;
    // Spread the brighter half of the slider over the remaining contrast
    // range. Use the same factor for all surfaces to keep panels distinct.
    const ceiling = (limit / luminance(reference)) ** (1 / 2.4);
    return 1 + (percent / 100 - 1) * Math.max(0, Math.min(1, ceiling - 1));
  }

  // Keep the requested swatch in settings. Constrain only its rendered tone
  // so pale text and links still contrast with the dark library surfaces.
  function readable(hex, background) {
    const parts = hex.slice(1).match(/../g).map(value => parseInt(value, 16));
    const limit = background ? .029 : .40;
    if (background ? luminance(hex) <= limit : luminance(hex) >= limit) return hex;
    const mix = weight => "#" + parts.map(part =>
      Math.round(part + ((background ? 0 : 255) - part) * weight).toString(16).padStart(2, "0")).join("");
    let low = 0, high = 1;
    for (let round = 0; round < 9; round++) {
      const mid = (low + high) / 2;
      const light = luminance(mix(mid));
      if (background ? light > limit : light < limit) low = mid;
      else high = mid;
    }
    return mix(high);
  }

  const palette = () => themes.find(theme => theme.id === selected.palette);
  const level = key => selected[key] ?? 100;
  const customTone = key => selected[key] && saturate(selected[key], level(key + "Saturation"));

  function apply(updateSky = true) {
    const root = document.documentElement;
    if (updateSky) bannerSky.update(selected);
    root.dataset.theme = selected.palette;
    root.dataset.scene = selected.artwork;
    const theme = palette();
    const bg = customTone("backdrop");
    const accent = customTone("accent");
    root.toggleAttribute("data-backdrop", !!bg);
    // Clear preset overrides when using a custom backdrop. CSS then derives
    // the panel and sidebar colors from that backdrop as usual.
    const backdropLevel = level("backdropSaturation"), accentLevel = level("accentSaturation");
    const base = bg && readable(bg, true);
    const factor = backdropFactor(level("backdropBrightness"),
      base || saturate(theme.panel, backdropLevel), bg ? .029 : .048);
    const surface = (hex, scale = factor) => {
      if (bg || (backdropLevel === 100 && scale === 1)) return "";
      return brightness(saturate(hex, backdropLevel), scale);
    };
    const highlight = hex => accentLevel === 100 ? "" : saturate(hex, accentLevel);
    root.style.setProperty("--bg", bg ? brightness(base, factor) : surface(theme.background));
    root.style.setProperty("--backdrop-light", bg && factor < 1 ? level("backdropBrightness") + "%" : "");
    root.style.setProperty("--sidebar", surface(theme.sidebar));
    root.style.setProperty("--panel", surface(theme.panel));
    // Keep the palette's outlines visible even against a fully black panel.
    root.style.setProperty("--edge", surface(theme.edge, Math.max(1, factor)));
    root.style.setProperty("--hero-start", surface(theme.start));
    root.style.setProperty("--hero-end", surface(theme.end));
    const customAccent = accent && readable(accent, false);
    root.style.setProperty("--accent", customAccent || highlight(theme.accent));
    root.style.setProperty("--focus", customAccent || highlight(theme.focus));
    root.style.setProperty("--on-accent", accent ? "#151b25" : highlight(theme.ink));
  }

  function receive(settings) {
    themes = settings.themes;
    favorites = settings.favorites || [];
    if (pending || colorTimer) return;
    selected = settings.selection;
    apply();
  }

  function save() {
    window.clearTimeout(colorTimer);
    colorTimer = undefined;
    const snapshot = { ...selected };
    pending++;
    queued = queued.then(() => api("appearance", snapshot)).catch(error => announce(error.message, true))
      .finally(() => { pending--; });
  }

  function change(update, delay = false) {
    selected = { ...selected, ...update };
    // A color drag should not repaint the animated scene on every input event.
    apply("artwork" in update || "daylight" in update);
    if (delay) {
      window.clearTimeout(colorTimer);
      colorTimer = window.setTimeout(save, 140);
    } else {
      save();
    }
  }

  const swatches = [
    ["Carbon", "#101215"], ["Slate", "#212330"], ["Midnight", "#15243b"], ["Lagoon", "#122832"],
    ["Jade", "#10352e"], ["Pine", "#13291a"], ["Olive", "#252217"], ["Copper", "#341e13"],
    ["Plum", "#34182a"], ["Iris", "#261b38"],
  ];

  function daylightPanel(dialog, goBack) {
    const {defaults,speeds,duration,read,remaining} = bannerClock;
    const get = () => selected.daylight || defaults;
    const set = (patch,drag=false) => {
      change({daylight:{...get(),...patch}},drag);
      render(read(get()));
    };
    function mode(next) {
      const now=Date.now(), current=read(get(),now);
      set({mode:next,minutes:current.minute(current.ms),anchor:now});
    }
    const row=(...children)=>element("div",{class:"day-row"},children);
    const label=(text,id)=>element("label",{for:id},text);
    const field=(name,id,max)=>element("input",{id,type:"range",min:0,max,step:1,"aria-label":name});
    const capsule=element("span",{class:"day-phase"});
    const clock=element("strong",{class:"day-clock"});
    const cityName=element("span",{class:"day-city"});
    const preview=element("div",{class:"day-preview"},bannerSky.layer(),capsule,clock,cityName,atom());
    const city=element("select",{id:"sky-city","aria-label":"Location"},
      bannerSun.cities.map(c=>element("option",{value:c.id},c.name)));
    const map=element("canvas",{class:"day-map",width:720,height:360,role:"img"});
    const chart=element("canvas",{class:"day-curve",width:760,height:176,"aria-hidden":"true"});
    const tickLabels=Array.from({length:5},()=>element("span"));
    const dawn=element("b"), dusk=element("b"), left=element("span");
    const length=field("One day lasts","sky-length",speeds.length-1);
    const time=field("Time of day","sky-time",1439);
    const lengthText=element("b"), wallTime=element("b");
    const move=element("input",{type:"checkbox",id:"sky-motion","aria-label":"Scene motion"});
    const restore=button("Original artwork",()=>mode(get().mode==="original"?"real":"original"),"day-link");
    const modes=[["real","Real time"],["cycle","Cycle"],["manual","Set time"]].map(([value,name])=>
      button(name,()=>mode(value),"day-choice",{"data-mode":value}));
    const speed=element("div",{class:"day-adjust"},
      row(label("One day lasts","sky-length"),lengthText),length,row(element("span",{},"15 sec"),element("span",{},"24 hr")));
    const jump=(text,which,fallback)=>button(text,()=>{
      const info=read(get()), event=info.day[which];
      set({minutes:event===null || !which ? fallback : info.minute(event)});
    },"day-jump");
    const manual=element("div",{class:"day-adjust"},
      row(label("Time of day","sky-time"),wallTime),time,
      row(jump("Dawn","rise",360),jump("Noon","noon",720),jump("Sunset","set",1080),jump("Night","",1320)));
    const note=element("p",{class:"day-note"});
    const reduced=bannerClock.reduce;
    const motionNote=element("small",{class:"day-motion-note"});
    function render(info) {
      const value=get(), {day,ms,city:place,format}=info;
      const original=value.mode==="original";
      const write=(el,text)=>{ if (el.textContent!==text) el.textContent=text; };
      write(capsule,original?"Original light":info.phase);
      write(clock,format(ms)); write(cityName,place.name);
      if (city.value!==place.id) city.value=place.id;
      city.dataset.zone=place.zone;
      for (const choice of modes) choice.setAttribute("aria-pressed",String(choice.dataset.mode===value.mode));
      write(left,remaining(info));
      write(dawn,format(day.rise)); write(dusk,format(day.set));
      tickLabels.forEach((el,i)=>{
        const text=format(day.start+(day.end-day.start)*i/4).replace(":00","");
        write(el,text==="12 PM"?"Noon":text);
      });
      speed.hidden=value.mode!=="cycle";
      manual.hidden=value.mode!=="manual";
      note.hidden=!original && value.mode!=="real";
      write(note,original?"Showing the original artwork. Pick a mode to turn lighting back on.":
        "Follows the local clock in "+place.name+". Drag the sun curve to try another time.");
      const seconds=duration(value.duration);
      write(lengthText,seconds);
      length.value=String(speeds.reduce((best,s,i)=>
        Math.abs(s-value.duration)<Math.abs(speeds[best]-value.duration)?i:best,0));
      length.setAttribute("aria-valuetext",seconds);
      if (!manual.hidden) {
        time.value=String(value.minutes);
        time.setAttribute("aria-valuetext",format(ms));write(wallTime,format(ms));
      }
      move.checked=value.motion && !original && !reduced.matches;
      move.disabled=original || reduced.matches;
      motionNote.hidden=!reduced.matches && (value.mode!=="cycle" || value.motion);
      write(motionNote,reduced.matches ? "Reduce Motion is on." : "Cycle paused. Turn on Scene motion to play.");
      restore.setAttribute("aria-pressed",String(original));
      map.setAttribute("aria-label","Day and night around the world at "+format(ms)+" in "+place.name);
      skyCharts.map(map,ms,place);
      skyCharts.graph(chart,ms,place,day);
    }
    city.onchange=()=>set({city:city.value});
    move.onchange=()=>set(bannerClock.setMotion(get(),move.checked));
    length.oninput=()=>{
      const now=Date.now(), info=read(get(),now);
      set({duration:speeds[Number(length.value)],anchor:now,minutes:info.minute(info.ms)},true);
    };
    time.oninput=()=>set({minutes:Number(time.value)},true);
    map.onclick=event=>{
      const rect=map.getBoundingClientRect();
      const distance=place=>Math.hypot((place.lon+180)/360*rect.width-(event.clientX-rect.left),
        (90-place.lat)/180*rect.height-(event.clientY-rect.top));
      const nearest=bannerSun.cities.reduce((a,b)=>distance(a)<distance(b)?a:b);
      set({city:nearest.id});
    };
    function scrub(event) {
      const {left,width}=chart.getBoundingClientRect();
      const {day,minute}=read(get());
      const position=Math.min(1,Math.max(0,(event.clientX-left)/width));
      set({mode:"manual",minutes:minute(day.start+(day.end-day.start-1)*position)},true);
    }
    chart.onpointerdown=event=>{
      if (event.button!==0 || !event.isPrimary) return;
      chart.setPointerCapture(event.pointerId);
      scrub(event);
    };
    chart.onpointermove=event=>{if(chart.hasPointerCapture(event.pointerId)) scrub(event);};
    chart.onpointerup=event=>{if(chart.hasPointerCapture(event.pointerId)) scrub(event);};
    const back=button("‹ Appearance",goBack,"day-link",{"aria-label":"Back to Appearance"});
    const section=element("div",{class:"day-panel"},
      element("div",{class:"day-header"},back,element("h2",{id:"day-title"},"Day & night"),
        button("Done",()=>dialog.close(),"button primary")),
      preview,
      element("div",{class:"day-columns"},
        element("div",{},
          element("div",{class:"day-modes",role:"group","aria-label":"Daylight mode"},modes),
          element("div",{class:"day-graph"},row(element("strong",{},"Daylight"),left),chart,row(tickLabels)),
          element("div",{class:"day-events"},row(element("span",{},"Sunrise ",dawn),element("span",{},"Sunset ",dusk))),
          speed,manual,note),
        element("div",{class:"day-location"},label("Location","sky-city"),city,map,
          element("small",{},"Tap a dot or choose a city from the list."),
          element("div",{class:"day-switch"},element("label",{for:"sky-motion"},"Scene motion",move),restore),
          motionNote)));
    render(read(get()));
    bannerSky.panel(render);
    return section;
  }

  function favoriteControls(restore) {
    const list = element("div", {id:"favorite-looks", class:"favorite-list"});
    const count = element("span");
    const toggle = button([element("span", {"aria-hidden":"true"}, "★"), "Favorites", count],
      () => expand(list.hidden), "favorite-toggle", {"aria-controls":list.id});
    const add = button("＋ Save current", () => edit(), "day-link", {"aria-label":"Save current"});
    const editor = element("form", {class:"favorite-editor", hidden:true});
    const message = element("div", {class:"favorite-message", role:"status"});
    const section = element("section", {class:"favorite-looks", "aria-label":"Favorite appearances"},
      element("div", {class:"favorite-tools"}, toggle, add), editor, message, list);
    let cards = [];
    function expand(open) {
      list.hidden = !open || !favorites.length;
      toggle.setAttribute("aria-expanded", String(!list.hidden));
    }
    function markCurrent() {
      for (const {item, control} of cards) {
        const look = item.selection;
        const matches = look.palette === selected.palette && look.artwork === selected.artwork &&
          ["backdrop","accent"].every(key => look[key]?.toLowerCase() === selected[key]?.toLowerCase()) &&
          ["backdropBrightness","backdropSaturation","accentSaturation"].every(key => (look[key] ?? 100) === level(key)) &&
          Object.keys(bannerClock.defaults).every(key => look.daylight?.[key] === selected.daylight?.[key]);
        control.setAttribute("aria-pressed", String(matches));
      }
    }
    function render() {
      count.textContent = favorites.length || "";
      toggle.disabled = !favorites.length;
      expand(true);
      cards = favorites.map(item => {
        const look = item.selection;
        const theme = themes.find(entry => entry.id === look.palette);
        const accent = saturate(look.accent || theme.accent, look.accentSaturation);
        const art = element("span", {class:"favorite-art", "data-scene":look.artwork, "aria-hidden":"true"});
        art.style.setProperty("--dot-color", look.accent ? readable(accent, false) : accent);
        art.style.setProperty("--tile", look.backdrop || theme.background);
        const label = element("span", {class:"favorite-label"}, element("strong", {}, item.name),
          element("small", {}, theme.name + " · " + (look.backdropBrightness ?? 100) + "% brightness"));
        const control = button([art, label], () => {
          dismiss();
          restore(look);
        }, "favorite-apply", {"aria-label":"Apply " + item.name, title:item.name});
        const remove = button("×", () => edit(item), "favorite-remove",
          {"aria-label":"Remove " + item.name, title:"Remove " + item.name});
        return {item, control, card:element("div", {class:"favorite-card"}, control, remove)};
      });
      list.replaceChildren(...cards.map(entry => entry.card));
      markCurrent();
    }
    function dismiss() {
      editor.hidden = true;
      message.textContent = "";
      editor.replaceChildren();
    }
    function edit(item) {
      dismiss();
      const name = element("input", {type:"text", maxlength:48, required:true, autocomplete:"off",
        "aria-label":"Favorite name", placeholder:"Favorite name", value:palette().name + " · " + level("backdropBrightness") + "%"});
      const submit = element("button", {type:"submit", class:"button primary"}, item ? "Remove favorite" : "Save favorite");
      const cancel = button("Cancel", () => { dismiss(); add.focus(); });
      editor.replaceChildren(item ? element("span", {}, "Remove “" + item.name + "” from Favorites?") : name,
        element("div", {}, submit, cancel));
      editor.hidden = false;
      editor.onsubmit = async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const request = item ? {action:"remove", id:item.id} : {action:"add", name:name.value, selection:selected};
        submit.disabled = true;
        try {
          const result = await api("appearance/favorites", request);
          favorites = result.favorites;
          render();
          dismiss();
          (item ? add : cards[0].control).focus({preventScroll:true});
        } catch (error) {
          message.textContent = error.message;
          submit.disabled = false;
          if (!section.isConnected) announce(error.message, true);
        }
      };
      section.closest("dialog").scrollTop = 0;
      if (item) cancel.focus();
      else { name.focus(); name.select(); }
    }
    render();
    return {section, markCurrent};
  }

  function picker(trigger) {
    const dialog = document.querySelector("#appearance");
    const sceneName = element("strong");
    const paletteName = element("span");
    const hint = element("p", {class:"tone-hint", role:"status"});
    const editors = {};
    const sliders = {};
    const {defaults, reduce, playing, setMotion} = bannerClock;
    const motion = element("input",{type:"checkbox",id:"banner-motion"});
    const preview = button("Preview",()=>previewMotion(!trial),"try-motion",
      {title:"Try the animation for 12 seconds without saving"});
    const reduced = element("small",{},"Reduce Motion is on");
    const sample = element("div",{class:"appearance-preview","aria-hidden":"true"},
      bannerSky.layer(),sceneName,paletteName,atom());
    let trial, previewTimer;
    function refreshMotion() {
      motion.checked = playing(selected.daylight || defaults);
      motion.disabled = reduce.matches;
      reduced.hidden = !reduce.matches;
      preview.hidden = reduce.matches || motion.checked;
      preview.textContent = trial ? "Stop preview" : "Preview";
      preview.setAttribute("aria-pressed",String(!!trial));
      sample.toggleAttribute("data-preview",!!trial);
    }
    function previewMotion(start) {
      clearTimeout(previewTimer);
      trial = start ? setMotion(selected.daylight || defaults,true) : null;
      bannerSky.preview(trial);
      refreshMotion();
      if (trial) previewTimer = setTimeout(()=>previewMotion(false),12000);
    }
    motion.onchange = () => {
      const value = setMotion(trial || selected.daylight || defaults,motion.checked);
      previewMotion(false);
      change({daylight:value});
      refreshMotion();
      savedLooks.markCurrent();
    };
    const stopPreview = () => previewMotion(false);
    reduce.addEventListener("change",stopPreview);
    document.addEventListener("visibilitychange",stopPreview);

    function colorField(key, title) {
      const chip = element("input", {type:"color", "aria-label":title + " color"});
      const field = element("input", {type:"text", maxlength:7, spellcheck:"false",
        autocomplete:"off", autocapitalize:"characters", "aria-label":title + " hex"});
      editors[key] = {chip, field};
      chip.addEventListener("input", () => {
        change({[key]:chip.value}, true);
        refresh();
      });
      field.addEventListener("input", () => {
        const value = field.value.trim();
        if (!/^#?[0-9a-f]{6}$/i.test(value)) {
          field.setAttribute("aria-invalid", "true");
          hint.textContent = "Enter six hex digits, like #142334.";
          return;
        }
        change({[key]:"#" + value.slice(-6).toLowerCase()}, true);
        refresh(field);
      });
      field.addEventListener("blur", () => refresh());
      field.addEventListener("keydown", event => {
        if (event.key === "Enter") field.blur();
      });
      return element("div", {class:"tone-field"}, title,
        element("div", {class:"tone-entry"}, chip, field));
    }

    function toneSlider(key, title, channel) {
      const id = key.replace(/[A-Z]/g, letter => "-" + letter.toLowerCase());
      const input = element("input", {id, type:"range", min:0, max:200, step:1});
      const value = element("output", {for:id});
      sliders[key] = {input, value, channel};
      input.addEventListener("input", () => {
        change({[key]:input.valueAsNumber}, true);
        refresh();
      });
      return element("div", {class:"tone-slider"},
        element("label", {for:id}, title), value, input);
    }

    const scale = (low, high) => element("div", {class:"tone-scale"}, element("span", {}, "0% " + low),
      element("span", {}, "100% Original"), element("span", {}, "200% " + high));

    function refresh(typing) {
      refreshMotion();
      savedLooks.markCurrent();
      const active = palette();
      const background = selected.backdrop || active.background;
      sceneName.textContent = scenes.find(([key]) => key === selected.artwork)[1];
      const customized = selected.backdrop || selected.accent || Object.keys(sliders).some(key => level(key) !== 100);
      paletteName.textContent = active.name + (customized ? " · Custom" : "");
      for (const [key, {input, value, channel}] of Object.entries(sliders)) {
        const percent = level(key);
        input.value = percent;
        value.value = percent + "%";
        input.setAttribute("aria-valuetext", value.value);
        if (!channel) continue;
        const tone = selected[channel] || (channel === "backdrop" ? active.edge : active.accent);
        input.style.setProperty("--neutral", saturate(tone, 0));
        input.style.setProperty("--original", tone);
        input.style.setProperty("--vivid", saturate(tone, 200));
      }
      for (const option of artworks)
        option.setAttribute("aria-pressed", String(option.dataset.artwork === selected.artwork));
      for (const option of shades)
        option.setAttribute("aria-pressed", String(option.dataset.shade === background.toLowerCase()));
      for (const [key, {field, chip}] of Object.entries(editors)) {
        const value = key === "backdrop" ? background : selected.accent || active.accent;
        chip.value = value;
        field.removeAttribute("aria-invalid");
        if (field !== typing) field.value = value.toUpperCase();
      }
      const bg = customTone("backdrop"), accent = customTone("accent");
      hint.textContent = (bg && readable(bg, true) !== bg) || (accent && readable(accent, false) !== accent)
        ? "Preview adjusted for text contrast." : "";
    }

    function choose(update) {
      change(update);
      refresh();
    }

    const artworks = scenes.map(([artwork, name]) => element("button", {type:"button",
      class:"palette-option background-option", "data-artwork":artwork, onclick:() => choose({artwork})},
      element("span", {class:"palette-swatch", "aria-hidden":"true"}, artwork === "none" && atom()),
      element("strong", {}, name)));
    const palettes = themes.map(theme => element("label", {class:"palette-option", "data-palette":theme.id},
      element("input", {type:"radio", name:"banner-palette", value:theme.id, checked:theme.id === selected.palette,
        onchange:() => choose({palette:theme.id, backdrop:null})}),
      element("span", {class:"palette-swatch", "aria-hidden":"true"}), theme.name));
    const savedLooks = favoriteControls(look => {
      stopPreview();
      // Replace the entire selection. Old favorites may omit daylight or sliders.
      selected = {...look};
      apply();
      save();
      for (const swatch of palettes)
        swatch.querySelector("input").checked = swatch.dataset.palette === look.palette;
      refresh();
    });
    const shades = swatches.map(([name, color]) => {
      const swatch = button("", () => choose({backdrop:color}), "tone-chip",
        {"aria-label":name + " backdrop", "data-shade":color, title:name + " " + color.toUpperCase()});
      swatch.style.setProperty("--shade", color);
      return swatch;
    });
    const advanced = element("details", {class:"tone-options"},
      element("summary", {}, "Advanced colors"),
      toneSlider("backdropBrightness", "Backdrop brightness"),
      scale("Black", "Brighter"),
      toneSlider("backdropSaturation", "Backdrop saturation", "backdrop"),
      toneSlider("accentSaturation", "Accent saturation", "accent"),
      scale("Gray", "Vivid"),
      element("div", {class:"tone-swatches", role:"group", "aria-label":"Backdrop swatches"}, shades),
      element("div", {class:"tone-fields"}, colorField("backdrop", "Backdrop"), colorField("accent", "Accent")),
      hint);
    advanced.addEventListener("toggle", () => {
      if (advanced.open) advanced.scrollIntoView({block:"nearest"});
    });
    const reset = button("Reset colors", () => choose({
      accent:null, backdrop:null, accentSaturation:100, backdropSaturation:100, backdropBrightness:100
    }), "tone-reset");
    const advancedLink = button("Advanced settings", () => {
      stopPreview();
      const closePanel = () => {
        bannerSky.panel(null);
        panel.remove();
        dialog.removeAttribute("data-day");
        dialog.setAttribute("aria-labelledby","appearance-title");
        dialog.scrollTop = 0;
        refreshMotion();
        savedLooks.markCurrent();
        advancedLink.focus({preventScroll:true});
      };
      const panel = daylightPanel(dialog,closePanel);
      dialog.setAttribute("data-day","");
      dialog.setAttribute("aria-labelledby","day-title");
      dialog.append(panel);
      dialog.scrollTop = 0;
      panel.querySelector("button").focus({preventScroll:true});
    }, "day-link");
    dialog.replaceChildren(
      element("div", {class:"appearance-head"},
        element("div", {class:"appearance-title"}, element("h2", {id:"appearance-title"}, "Appearance"), advancedLink,
          button("Done", () => dialog.close(), "button primary")),
        sample,
        element("div",{class:"day-switch quick-motion"},
          element("label",{for:"banner-motion"},"Animate banner",motion),preview,reduced)),
      savedLooks.section,
      element("div", {class:"appearance-settings"},
        element("fieldset", {class:"artwork-options"}, element("legend", {}, "Banner artwork"), artworks),
        element("div", {class:"palette-settings"},
          element("fieldset", {class:"theme-options"}, element("legend", {}, "Color palette"), palettes),
          element("div", {class:"tone-controls"}, advanced, reset))));
    refresh();
    dialog.addEventListener("close", () => {
      reduce.removeEventListener("change",stopPreview);
      document.removeEventListener("visibilitychange",stopPreview);
      stopPreview();
      bannerSky.panel(null);
      dialog.removeAttribute("data-day");
      dialog.setAttribute("aria-labelledby","appearance-title");
      dialog.replaceChildren();
      if (colorTimer) save();
      if (trigger.isConnected) trigger.focus({preventScroll:true});
    }, {once:true});
    dialog.showModal();
    // Focusing a lower artwork tile can scroll the preview offscreen in Safari.
    dialog.querySelector(".appearance-title .primary").focus({preventScroll:true});
    dialog.scrollTop = 0;
  }

  function controls() {
    return [
      bannerSky.layer(),
      element("span", { class: "hero-atom-slot", "aria-hidden": "true" }, atom()),
      button("", event => picker(event.currentTarget), "hero-appearance-button",
        { "aria-label": "Change appearance", "aria-haspopup": "dialog" }),
    ];
  }

  return { receive, controls };
})();
