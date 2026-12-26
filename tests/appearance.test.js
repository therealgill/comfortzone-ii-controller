const A = require(process.argv[2]); const assert = require("assert");
const d = (y, m, dd) => new Date(y, m - 1, dd);
assert.equal(A.easter(2026).toDateString(), d(2026, 4, 5).toDateString()); assert.equal(A.easter(2025).toDateString(), d(2025, 4, 20).toDateString());
assert.equal(A.easter(2024).toDateString(), d(2024, 3, 31).toDateString());
assert.equal(A.nthWeekday(2026, 11, 4, 4).toDateString(), d(2026, 11, 26).toDateString());   // Thanksgiving 2026
const h = (y, m, dd, off) => A.holidayFor(d(y, m, dd), off);
assert.equal(h(2026, 10, 1), "halloween"); assert.equal(h(2026, 10, 31), "halloween"); assert.equal(h(2026, 9, 30), null);
assert.equal(h(2026, 11, 1), "thanksgiving"); assert.equal(h(2026, 11, 26), "thanksgiving"); assert.equal(h(2026, 11, 27), null);
assert.equal(h(2026, 12, 1), "christmas"); assert.equal(h(2026, 12, 26), "christmas"); assert.equal(h(2026, 12, 27), null);
assert.equal(h(2026, 12, 31), "newyear"); assert.equal(h(2027, 1, 1), "newyear"); assert.equal(h(2027, 1, 3), null);
assert.equal(h(2027, 1, 10), "mardigras");                     // carnival season runs Jan 6 to Fat Tuesday
assert.equal(h(2027, 2, 10), "valentine");                     // shorter window wins inside carnival season
assert.equal(h(2026, 7, 4), "july4"); assert.equal(h(2026, 3, 17), "stpatrick"); assert.equal(h(2026, 3, 30), "easter");
assert.equal(h(2026, 4, 5), "easter"); assert.equal(h(2026, 4, 6), null);
assert.equal(h(2026, 12, 10), "hanukkah");                     // 25 Kislev 5787 = Dec 5 2026 (8 days)
assert.equal(h(2026, 12, 4), "christmas"); assert.equal(h(2026, 12, 5), "hanukkah"); assert.equal(h(2026, 12, 12), "hanukkah"); assert.equal(h(2026, 12, 13), "christmas");
assert.equal(h(2026, 12, 10, ["hanukkah"]), "christmas");
assert.equal(h(2026, 5, 20), null);
// seasons, hemisphere
assert.equal(A.season(d(2026, 4, 1), 30), "spring"); assert.equal(A.season(d(2026, 7, 1), 30), "summer"); assert.equal(A.season(d(2026, 10, 15), 30), "fall"); assert.equal(A.season(d(2026, 1, 15), 30), "winter");
assert.equal(A.season(d(2026, 7, 1), -33), "winter"); assert.equal(A.season(d(2026, 4, 1), -33), "fall"); assert.equal(A.season(d(2026, 7, 1), null), "summer");
// layering: holiday beats season; toggles gate each
const st = (o = {}) => Object.assign(A.DEFAULTS(), o);
assert.equal(A.themeFor(d(2026, 10, 10), 30, st({hol: true, season: true})).id, "halloween");
assert.equal(A.themeFor(d(2026, 10, 10), 30, st({season: true})).id, "fall");
assert.equal(A.themeFor(d(2026, 10, 10), 30, st({hol: true})).id, "halloween");
assert.equal(A.themeFor(d(2026, 5, 20), 30, st({hol: true})).id, "standard");
assert.equal(A.themeFor(d(2026, 5, 20), 30, st({hol: true, season: true})).id, "spring");
assert.equal(A.themeFor(d(2026, 10, 10), 30, st(), "christmas").id, "christmas");              // preview forces a theme
assert.equal(A.themeFor(d(2026, 10, 10), 30, st()).id, "standard");
// ramp: cold -> mild -> hot, strongest at the ends
const pal = A.palette("standard", st());
const c = A.ramp(20, 20, 100, pal), m = A.ramp(60, 20, 100, pal), hh = A.ramp(100, 20, 100, pal), over = A.ramp(130, 20, 100, pal);
assert.equal(c.color, pal.cold); assert.equal(m.color, pal.mild); assert.equal(hh.color, pal.hot); assert.equal(over.color, pal.hot);
assert.ok(c.k === 1 && hh.k === 1 && m.k < .35); assert.equal(A.ramp(null, 20, 100, pal), null); assert.equal(A.ramp(50, 80, 80, pal), null);
// blue for cold, red for hot
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)); assert.ok(rgb(c.color)[2] > rgb(c.color)[0]); assert.ok(rgb(hh.color)[0] > rgb(hh.color)[2]);
// overrides win; junk is ignored; reset by removing
assert.equal(A.palette("halloween", st({colors: {halloween: {hot: "#00ff00"}}})).hot, "#00ff00");
assert.equal(A.palette("halloween", st({colors: {halloween: {hot: "red"}}})).hot, A.THEMES.halloween.pal[2]);
const ld = A.load(JSON.stringify({bg: true, zone: "yes", colors: {fall: {cold: "#112233", hot: "bad"}, bogus: {cold: "#000000"}}, range: {o: [50, 40], i: [60, 80]}, off: ["hanukkah", "x"]}));
assert.ok(ld.bg === true && ld.zone === false && ld.colors.fall.cold === "#112233" && !ld.colors.fall.hot && !ld.colors.bogus);
assert.deepEqual(ld.range.o, [20, 100]); assert.deepEqual(ld.range.i, [60, 80]); assert.deepEqual(ld.off, ["hanukkah"]);
assert.deepEqual(A.load("not json"), A.DEFAULTS()); assert.deepEqual(A.load(null), A.DEFAULTS());
// compute
let r = A.compute(st({bg: true}), d(2026, 5, 20), 30, 95);
assert.equal(r.theme.id, "standard"); assert.ok(r.tint && r.accent === null && !r.fx && r.tint.k > .8);
r = A.compute(st({bg: true, hol: true}), d(2026, 10, 10), 30, 95); assert.equal(r.theme.id, "halloween"); assert.equal(r.accent, "#ff7a00"); assert.ok(r.fx.list.includes("🎃"));
r = A.compute(st({hol: true}), d(2026, 10, 10), 30, 95); assert.ok(r.tint && r.tint.color === A.THEMES.halloween.pal[1] && r.tint.k === .5);     // flat wash without temperature shading
r = A.compute(st({}), d(2026, 10, 10), 30, 95); assert.equal(r.tint, null);
r = A.compute(st({bg: true}), d(2026, 5, 20), 30, null); assert.equal(r.tint, null);
r = A.compute(st({season: true, deco: false}), d(2026, 10, 10), 30, 70); assert.equal(r.fx, null);
r = A.compute(st({season: true}), d(2026, 7, 10), 30, 70); assert.equal(r.fx, null);   // summer has no falling icons
assert.deepEqual(A.zoneShade(72, st(), pal), null); assert.ok(A.zoneShade(80, st({zone: true}), pal).color);
// legibility: page text over the strongest tint, both themes, every theme and colour
// page background and card (sheet) backgrounds, at the CSS maximums, with the stronger dim text used when shading is on
const bgs = {dark: ["#e7f1f4", "#bcd1d9", "#0a1318", .30], light: ["#10252e", "#2f434b", "#e4ebee", .34], "dark card": ["#e7f1f4", "#bcd1d9", "#101e25", .30], "light card": ["#10252e", "#2f434b", "#f7fafb", .34]}; let worst = 99;
for (const id of Object.keys(A.THEMES)) for (const col of A.THEMES[id].pal) for (const [mode, [ink, ink2, bg, mx]] of Object.entries(bgs)) {
  const over = A.mix(bg, col, mx); worst = Math.min(worst, A.contrast(ink, over));
  if (A.contrast(ink, over) < 6) throw new Error(`low contrast ${id} ${col} ${mode} ${A.contrast(ink, over).toFixed(2)}`);
  if (A.contrast(ink2, over) < 4.5) throw new Error(`low secondary contrast ${id} ${col} ${mode} ${A.contrast(ink2, over).toFixed(2)}`);
}
console.log("ok; worst primary-text contrast", worst.toFixed(1));
