#!/usr/bin/env node
// slide.mjs - 拖动阿里云滑块验证码（CDP Input.dispatchMouseEvent，模拟真实鼠标轨迹）
// Usage: node slide.mjs <port>
const port = process.argv[2] || "9224";

const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = targets.find(t => t.type === "page");
if (!page) {
  console.error("no page target");
  process.exit(1);
}

const ws = new WebSocket(page.webSocketDebuggerUrl);
let nextId = 0;
const pending = new Map();
ws.addEventListener("message", (e) => {
  const msg = JSON.parse(e.data);
  if (msg.id && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
  }
});
await new Promise((res, rej) => { ws.addEventListener("open", res); ws.addEventListener("error", rej); });

function send(method, params = {}) {
  return new Promise((resolve) => {
    const id = ++nextId;
    pending.set(id, resolve);
    ws.send(JSON.stringify({ id, method, params }));
  });
}

// 1) 获取滑块与轨道尺寸
const r = await send("Runtime.evaluate", {
  expression: `(()=>{const s=document.getElementById('aliyunCaptcha-sliding-slider');const b=document.getElementById('aliyunCaptcha-sliding-body');if(!s||!b)return 'NO_EL';const sr=s.getBoundingClientRect(),br=b.getBoundingClientRect();return JSON.stringify({sx:sr.x+sr.width/2,sy:sr.y+sr.height/2,bw:br.width,sw:sr.width})})()`,
  returnByValue: true,
});
const val = r.result && r.result.result && r.result.result.value;
if (!val || val === "NO_EL") {
  console.log(val || "ERR");
  process.exit(1);
}
const { sx, sy, bw, sw } = JSON.parse(val);

// 2) 按下 → 分步拖动（模拟人类：先加速后减速 + 轻微纵向抖动）→ 释放
const dist = Math.round(bw - sw);
await send("Input.dispatchMouseEvent", { type: "mousePressed", x: sx, y: sy, button: "left", buttons: 1, clickCount: 1 });

const steps = 40;
for (let i = 1; i <= steps; i++) {
  const t = i / steps;
  // easeInOut 轨迹
  const eased = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  const x = Math.round(sx + dist * eased);
  const y = Math.round(sy + Math.sin(t * Math.PI * 2.5) * 1.5);
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "left", buttons: 1 });
  await new Promise((res) => setTimeout(res, 12 + Math.random() * 18));
}

await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: Math.round(sx + dist), y: sy, button: "left", buttons: 0, clickCount: 1 });
console.log("SLID_DONE dist=" + dist);
ws.close();
process.exit(0);
