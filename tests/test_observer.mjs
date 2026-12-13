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
  group_header: ["#main header [title*='info grup' i]"],
  quoted: ["[aria-label='Quoted message' i]", "div:has(> span.quoted-mention)"],
  quoted_text: ["span.quoted-mention", "span.selectable-text", "span[dir='auto']"],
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

// sebelum collector memverifikasi grup (setChat), tidak ada yang direkam
await w.__waAgent.scanVisible();
assert.equal(got.length, 0);
w.__waAgent.setChat("Grup Kantor");

// scanVisible: tangkap pesan di #main saja, emoji ikut terbaca
const ids = await w.__waAgent.scanVisible();
assert.equal(ids.length, 1);
assert.equal(got.length, 1);
assert.equal(got[0].text, "Rapat jam 2 👍");
assert.equal(got[0].chat_name, "Grup Kantor");
assert.equal(got[0].pre_text, "[10.15, 11/12/2026] Budi: ");

// scan ulang tidak mengirim dobel
await w.__waAgent.scanVisible();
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
await w.__waAgent.scanVisible();
assert.equal(got.at(-1).text, "Revisi anggaran");

// gelembung muncul dulu, isinya (copyable) dirender belakangan: tidak hilang
list.insertAdjacentHTML("beforeend", `<div data-id="false_${G}_A5_6281@c.us"></div>`);
await new Promise((r) => setTimeout(r, 20));
assert.notEqual(got.at(-1).data_id.split("_")[2], "A5");
w.document.querySelector(`[data-id*="_A5_"]`).insertAdjacentHTML("beforeend",
  `<div class="copyable-text" data-pre-plain-text="[10.20, 11/12/2026] Budi: ">` +
  `<span class="selectable-text">Isi telat dirender</span></div>`);
await new Promise((r) => setTimeout(r, 20));
assert.equal(got.at(-1).text, "Isi telat dirender");

// scanVisible menunggu push (promise) selesai
let resolved = false;
w.__waAgentPush = (batch) => new Promise((r) => setTimeout(() => { got.push(...batch); resolved = true; r(); }, 10));
list.insertAdjacentHTML("beforeend", msg("A6", "Pesan async"));
await w.__waAgent.scanVisible();
assert.equal(resolved, true);
assert.equal(got.at(-1).text, "Pesan async");

// pengaman kotak cari
w.document.body.insertAdjacentHTML("beforeend",
  `<div id="side"><div id="cari" contenteditable="true" tabindex="0"></div></div>`);
w.document.querySelector("#main").insertAdjacentHTML("beforeend",
  `<footer><div id="tulis" contenteditable="true" tabindex="0"></div></footer>`);
assert.equal(w.__waAgent.outsideChat(w.document.getElementById("cari")), true);
assert.equal(w.__waAgent.outsideChat(w.document.getElementById("tulis")), false);
w.document.getElementById("tulis").focus();
assert.equal(w.__waAgent.focusOutsideChat(), false);
w.document.getElementById("cari").focus();
assert.equal(w.__waAgent.focusOutsideChat(), true);

// daftar chat belum dibaca
assert.deepEqual([...w.__waAgent.unreadChats()], ["Grup Kantor"]);
// helper kirim: kolom tulis dan verifikasi pesan keluar
assert.equal(w.__waAgent.inComposer(w.document.getElementById("tulis")), true);
assert.equal(w.__waAgent.inComposer(w.document.getElementById("cari")), false);
assert.equal(w.__waAgent.lastOutgoingText(), null);
list.insertAdjacentHTML("beforeend",
  `<div data-id="true_${G}_Z1_6281@c.us"><div class="copyable-text" data-pre-plain-text="[11.00, 11/12/2026] Saya: ">` +
  `<span class="selectable-text">Siap, saya kirim <img alt="🙏"></span></div></div>`);
assert.equal(w.__waAgent.lastOutgoingText(), "Siap, saya kirim 🙏");
// doctor: kandidat input di luar chat, dan contoh pesan tanpa isi
const cands = w.__waAgent.inputCandidates();
assert.ok(cands.some((c) => c.ancestor_id === "cari"));
assert.ok(!cands.some((c) => c.ancestor_id === "tulis"));
const sample = w.__waAgent.messageSample(2);
assert.equal(sample.length, 2);
assert.equal(sample[1].data_id_bentuk, "true_…@g.us_…_…@c.us");
assert.equal(sample[1].panjang_teks, "Siap, saya kirim 🙏".length);
assert.ok(!JSON.stringify(sample).includes("Siap"));
// header grup: nama grup dan daftar anggota sama-sama terbaca
w.document.querySelector("#main header").insertAdjacentHTML("beforeend", `<span title="Rizki, Anda">Rizki, Anda</span>`);
assert.deepEqual([...w.__waAgent.headerTitles()], ["Grup Kantor", "Rizki, Anda"]);
const probe = w.__waAgent.domProbe();
assert.deepEqual([...probe.header], ["Grup Kantor", "Rizki, Anda"]);
assert.ok(Object.keys(probe.jid_attrs).some((k) => k.includes("#@g.us")));
assert.ok(!JSON.stringify(probe).includes("120363"));
assert.ok(!JSON.stringify(probe).includes("Siap"));
// --- format WA Web sekarang: data-id tanpa JID, arah pesan dari ikon ekor ---
const bubble = (id, text, tail) =>
  `<div data-id="${id}">${tail ? `<span data-icon="${tail}"></span>` : ""}` +
  `<div class="copyable-text" data-pre-plain-text="[09.00, 12/12/2026] X: ">` +
  `<span class="selectable-text">${text}</span></div></div>`;
w.document.querySelector("#main header [title='Rizki, Anda']").remove();
assert.equal(w.__waAgent.isGroupChat(), false);
w.document.querySelector("#main header").insertAdjacentHTML("beforeend",
  `<span title="klik di sini untuk melihat info grup"></span>`);
assert.equal(w.__waAgent.isGroupChat(), true);
const n0 = got.length;
list.insertAdjacentHTML("beforeend",
  bubble("AC00000000000001", "Dari orang lain", "tail-in") +
  bubble("AC00000000000002", "Lanjutan orang lain", null) +
  bubble("AC00000000000003", "Dari saya", "tail-out") +
  bubble("AC00000000000004", "Lanjutan saya", null));
await w.__waAgent.scanVisible();
const fresh = got.slice(n0).filter((m) => m.data_id.startsWith("AC"));
assert.deepEqual(fresh.map((m) => [m.data_id, m.from_me, m.is_group, m.chat_name]), [
  ["AC00000000000001", false, true, "Grup Kantor"],
  ["AC00000000000002", false, true, "Grup Kantor"],
  ["AC00000000000003", true, true, "Grup Kantor"],
  ["AC00000000000004", true, true, "Grup Kantor"],
]);
assert.equal(w.__waAgent.lastOutgoingText(), "Lanjutan saya");

// penanda grup kedua: daftar anggota diakhiri "Anda"
w.document.querySelector("#main header [title*='info grup']").remove();
assert.equal(w.__waAgent.isGroupChat(), false);
w.document.querySelector("#main header").insertAdjacentHTML("beforeend", `<span title="Rizki, Anda"></span>`);
assert.equal(w.__waAgent.isGroupChat(), true);

// kerangka HTML: struktur terlihat, isi teks tidak
const sk = w.__waAgent.messageSkeleton(-2).join("\n");
assert.ok(sk.includes("data-icon=tail-out"));
assert.ok(sk.includes("#teks(9)"));
assert.ok(!sk.includes("Dari saya"));

// skeleton per data-id dan ringkasan data-testid
assert.ok(w.__waAgent.messageSkeleton("AC00000000000003").join("\n").includes("data-icon=tail-out"));
assert.equal(typeof w.__waAgent.testidSummary(), "object");

// pindah grup: id pesan yang sama di grup lain tetap direkam sekali di sana
w.__waAgent.setChat(null);
list.insertAdjacentHTML("beforeend", bubble("AC00000000000009", "Saat pindah chat", "tail-in"));
await new Promise((r) => setTimeout(r, 20));
assert.ok(!got.some((m) => m.data_id === "AC00000000000009"));
w.__waAgent.setChat("Grup Lain");
await w.__waAgent.scanVisible();
assert.ok(got.some((m) => m.data_id === "AC00000000000009" && m.chat_name === "Grup Lain"));
assert.ok(got.some((m) => m.data_id === "AC00000000000001" && m.chat_name === "Grup Lain"));
// balasan (reply): blok kutipan direkam terpisah, teks utama bukan teks kutipan
list.insertAdjacentHTML("beforeend",
  `<div data-id="AC00000000000010"><span data-icon="tail-in"></span>` +
  `<div class="copyable-text" data-pre-plain-text="[09.05, 12/12/2026] Budi: ">` +
  `<div aria-label="Quoted message" role="button"><span dir="auto">Andi</span>` +
  `<span class="quoted-mention" dir="ltr">SPOG manifest lama gimana?</span></div>` +
  `<span class="selectable-text">Upload ulang manifest</span></div></div>`);
await w.__waAgent.scanVisible();
const rep = got.find((m) => m.data_id === "AC00000000000010");
assert.equal(rep.text, "Upload ulang manifest");
assert.equal(rep.quoted_text, "SPOG manifest lama gimana?");
assert.equal(rep.quoted_author, "Andi");
assert.equal(got.find((m) => m.data_id === "AC00000000000001").quoted_text, null);
const sq = w.__waAgent.messageSample(1)[0];
assert.equal(sq.ada_kutipan, true);
assert.equal(sq.panjang_kutipan, "SPOG manifest lama gimana?".length);
// balasan ke pesan FOTO: blok kutipan tidak cocok selector "quoted" dan teks
// caption-nya span.selectable-text. Teks utama tetap balasan, bukan caption.
list.insertAdjacentHTML("beforeend",
  `<div data-id="AC00000000000011"><span data-icon="tail-in"></span>` +
  `<div class="copyable-text" data-pre-plain-text="[20.23, 13/12/2026] Rizki Arya: ">` +
  `<div role="button"><span dir="auto">Jidan</span><img src="blob:https://x/2">` +
  `<span class="selectable-text" dir="auto">pak ijin mau bertanya soal SPK pandu</span></div>` +
  `<span class="selectable-text" dir="ltr"><span role="button">@Kudeng Bisnis</span> bantu jawab</span></div></div>`);
await w.__waAgent.scanVisible();
const foto = got.find((m) => m.data_id === "AC00000000000011");
assert.equal(foto.text, "@Kudeng Bisnis bantu jawab");
console.log("observer.js: semua uji lolos");
