// Uji logika observer.js pada DOM tiruan WA Web (tanpa WhatsApp asli).
// Jalankan: npm i jsdom && node tests/test_observer.mjs
import { JSDOM } from "jsdom";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";

const SELECTORS = {
  main: ["#main"], main_title: ["#main header span[title]"],
  message: ["div[data-id]"], copyable: ["div.copyable-text[data-pre-plain-text]"],
  text: ["span.selectable-text"], media: ["img[src^='blob:']"],
  chat_row: ["#pane-side div[role='listitem']"], chat_row_title: ["span[title]"],
  unread_badge: ["span[aria-label*='unread' i]", "span[aria-label*='belum dibaca' i]"],
};
const G = "120363000000000000@g.us";
const msg = (id, text, pre = "[10.15, 11/12/2026] Budi: ") =>
  `<div data-id="false_${G}_${id}_6281@c.us"><div class="copyable-text" data-pre-plain-text="${pre}">` +
  `<span class="selectable-text">${text}</span></div></div>`;

const dom = new JSDOM(`<body>
  <div id="pane-side">
    <div role="listitem"><span title="Grup Kantor"></span><span aria-label="3 pesan belum dibaca">3</span></div>
    <div role="listitem"><span title="Keluarga"></span></div>
  </div>
  <div id="main"><header><span title="Grup Kantor">Grup Kantor</span></header>
    <div id="list">${msg("A1", "Rapat jam 2 <img alt='👍' class='emoji'>")}</div></div>
  <div id="luar">${msg("Z9", "di luar panel chat")}</div>
</body>`, { runScripts: "outside-only" });

const w = dom.window;
const got = [];
w.__waAgentSelectors = SELECTORS;
w.__waAgentPush = (batch) => got.push(...batch);
w.eval(readFileSync(new URL("../wa_agent/observer.js", import.meta.url), "utf8"));

// scanVisible: tangkap pesan di #main saja, emoji ikut terbaca
const ids = w.__waAgent.scanVisible();
assert.equal(ids.length, 1);
assert.equal(got.length, 1);
assert.equal(got[0].text, "Rapat jam 2 👍");
assert.equal(got[0].chat_name, "Grup Kantor");
assert.equal(got[0].pre_text, "[10.15, 11/12/2026] Budi: ");

// scan ulang tidak mengirim dobel
w.__waAgent.scanVisible();
assert.equal(got.length, 1);

// MutationObserver menangkap pesan baru
w.__waAgent.start();
const list = w.document.getElementById("list");
list.insertAdjacentHTML("beforeend", msg("A2", "Laporan sudah dikirim"));
// pesan media tanpa teks tetap dilaporkan (Python yang membuang)
list.insertAdjacentHTML("beforeend",
  `<div data-id="false_${G}_A3_6281@c.us"><img src="blob:https://x/1"></div>`);
// pesan yang teksnya belum dirender tidak ditandai "seen"
list.insertAdjacentHTML("beforeend", msg("A4", ""));
await new Promise((r) => setTimeout(r, 20));
assert.deepEqual(got.map((m) => m.data_id.split("_")[2]), ["A1", "A2", "A3"]);
assert.equal(got[2].has_media, true);
// setelah teks muncul, scan berikutnya menangkapnya
w.document.querySelector(`[data-id*="_A4_"] span.selectable-text`).textContent = "Revisi anggaran";
w.__waAgent.scanVisible();
assert.equal(got.at(-1).text, "Revisi anggaran");

// daftar chat belum dibaca
assert.deepEqual([...w.__waAgent.unreadChats()], ["Grup Kantor"]);
console.log("observer.js: semua uji lolos");
