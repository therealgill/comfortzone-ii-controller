/* Color schemes: loaded in the head of every page so the colors are right before anything is drawn.
   id: [name, mode, header color, [bg, sheet, text, heat, cool, ok]] */
(function () {
  var S = {"dark-plus":["Dark+","dark","#333333",["#1e1e1e","#252526","#d4d4d4","#ce9178","#569cd6","#89d185"]],
 "monokai":["Monokai","dark","#1e1f1a",["#272822","#2f302a","#f8f8f2","#fd971f","#66d9ef","#a6e22e"]],
 "dracula":["Dracula","dark","#191a21",["#21222c","#282a36","#f8f8f2","#ffb86c","#8be9fd","#50fa7b"]],
 "one-dark":["One Dark","dark","#1b1d23",["#21252b","#282c34","#bcc3cf","#d19a66","#61afef","#98c379"]],
 "nord":["Nord","dark","#242933",["#2e3440","#363d4b","#eceff4","#d08770","#88c0d0","#a3be8c"]],
 "github-dark":["GitHub Dark","dark","#010409",["#0d1117","#161b22","#e6edf3","#d29922","#58a6ff","#56d364"]],
 "tokyo-night":["Tokyo Night","dark","#16161e",["#1a1b26","#24283b","#c0caf5","#ff9e64","#7aa2f7","#9ece6a"]],
 "gruvbox-dark":["Gruvbox Dark","dark","#1d2021",["#282828","#32302f","#ebdbb2","#fe8019","#83a598","#b8bb26"]],
 "solarized-dark":["Solarized Dark","dark","#00212b",["#002b36","#073642","#eee8d5","#cb4b16","#268bd2","#9bb300"]],
 "night-owl":["Night Owl","dark","#010e1a",["#011627","#0b2942","#d6deeb","#f78c6c","#82aaff","#addb67"]],
 "high-contrast":["High Contrast","dark","#000000",["#000000","#0a0a0a","#ffffff","#ffd700","#6fc3df","#5dff9a"]],
 "light-plus":["Light+","light","#2c2c2c",["#e8e8e8","#ffffff","#1f1f1f","#c27d00","#0451a5","#116329"]],
 "solarized-light":["Solarized Light","light","#073642",["#eee8d5","#fdf6e3","#073642","#cb4b16","#268bd2","#5f6e00"]],
 "github-light":["GitHub Light","light","#24292f",["#eaeef2","#ffffff","#1f2328","#bf8700","#0969da","#17722f"]],
 "gruvbox-light":["Gruvbox Light","light","#3c3836",["#ebdbb2","#fbf1c7","#3c3836","#d65d0e","#458588","#5c5a0a"]],
 "quiet-light":["Quiet Light","light","#3a3a48",["#e9e9ef","#f5f5f5","#333333","#aa3731","#4b69c6","#2f6f14"]]};
  var h = document.documentElement;
  function stored(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function apply(id) {
    var s = S[id], t;
    if (s) { h.dataset.scheme = id; t = s[1]; }
    else { delete h.dataset.scheme; t = stored("czii-theme") === "light" ? "light" : "dark"; }
    h.dataset.theme = t;
    var m = document.querySelector("meta[name=theme-color]");
    if (m) m.content = s ? s[2] : (t === "light" ? "#10252e" : "#0d1a20");
  }
  window.CZSCHEMES = S;
  window.czApplyScheme = function (id) {
    try { id && S[id] ? localStorage.setItem("czii-scheme", id) : localStorage.removeItem("czii-scheme"); } catch (e) {}
    apply(id);
  };
  apply(stored("czii-scheme"));
})();
