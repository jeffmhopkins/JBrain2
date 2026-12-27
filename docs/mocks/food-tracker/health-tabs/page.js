// Page scaffold: four phones per direction (Today, Trends, Log in dark; one light).
function page(title, sub, frames) {
  document.body.innerHTML = `<p class="dir">${title}</p><p class="dirsub">${sub}</p><div class="frames">${frames.map((f, i) => `<div><p class="cap"><b>${f.cap}</b> · ${f.note}</p><div class="phone" id="p${i}"></div></div>`).join('')}</div>`;
  frames.forEach((f, i) => phone(`p${i}`, f.state));
}
