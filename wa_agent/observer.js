// Disuntikkan ke halaman WA Web lewat add_init_script.
// Selector diisi dulu oleh Python ke window.__waAgentSelectors.
// Pesan baru dikirim ke Python lewat window.__waAgentPush(batch).
// Script ini HANYA membaca DOM. Tidak ada fungsi mengetik atau mengirim pesan;
// pengetikan untuk outbox dilakukan Python, script ini hanya memberi pengecekan.
(() => {
  if (window.__waAgent) return;

  const S = () => window.__waAgentSelectors || {};
  const seen = new Set();
  // Grup yang sedang dibuka, diset Python lewat setChat() SETELAH header
  // diverifikasi. Selama null, tidak ada pesan yang direkam.
  let current = null;

  function q(root, key) {
    for (const sel of S()[key] || []) {
      const el = root.querySelector(sel);
      if (el) return el;
    }
    return null;
  }

  function qa(root, key) {
    for (const sel of S()[key] || []) {
      const els = root.querySelectorAll(sel);
      if (els.length) return Array.from(els);
    }
    return [];
  }

  // Teks + emoji (WA merender emoji sebagai <img alt="😀">).
  function textOf(el) {
    let out = "";
    const walk = (n) => {
      if (n.nodeType === 3) out += n.nodeValue;
      else if (n.nodeType === 1) {
        if (n.tagName === "IMG" && n.alt) out += n.alt;
        else if (n.tagName === "BR") out += "\n";
        else n.childNodes.forEach(walk);
      }
    };
    walk(el);
    return out;
  }

  // Semua teks kandidat judul di header chat. Header grup memuat nama grup
  // dan daftar anggota ("Rizki, Anda"), jadi kembalikan semuanya.
  function headerTitles() {
    const main = q(document, "main");
    if (!main) return [];
    const out = [];
    for (const sel of S().main_title || []) {
      for (const el of document.querySelectorAll(sel)) {
        const t = (el.getAttribute("title") || el.textContent || "").trim();
        if (t && !out.includes(t)) out.push(t);
      }
    }
    return out;
  }

  function chatName() {
    return headerTitles()[0] || null;
  }

  // Ambil satu gelembung pesan. Kembalikan null kalau belum siap/sudah dilihat.
  // Header chat grup: sebentar berisi "klik di sini untuk melihat info grup",
  // lalu berganti daftar anggota yang diakhiri "Anda"/"You" ("Rizki, Anda").
  function isGroupChat() {
    if (q(document, "group_header")) return true;
    return headerTitles().some((t) => /,\s*(Anda|You)\s*$/i.test(t));
  }

  function iconsOf(node) {
    return Array.from(node.querySelectorAll("[data-icon]")).map((e) => e.getAttribute("data-icon"));
  }

  // true = pesan dari akun ini, false = dari orang lain, null = tidak tahu.
  function fromMe(node) {
    const id = node.getAttribute("data-id") || "";
    if (id.startsWith("true_")) return true; // format data-id lama
    if (id.startsWith("false_")) return false;
    const icons = iconsOf(node);
    if (icons.some((i) => i.startsWith("tail-out"))) return true;
    if (icons.some((i) => i.startsWith("tail-in"))) return false;
    if (icons.some((i) => /^msg-(check|dblcheck|time)/.test(i))) return true;
    // Pesan berturut-turut tanpa "ekor": ikut gelembung sebelumnya.
    const main = q(document, "main");
    const all = main ? qa(main, "message") : [];
    const idx = all.indexOf(node);
    for (let i = idx - 1; i >= 0 && i >= idx - 30; i--) {
      const ic = iconsOf(all[i]);
      if (ic.some((x) => x.startsWith("tail-out"))) return true;
      if (ic.some((x) => x.startsWith("tail-in"))) return false;
    }
    return null;
  }

  // Blok kutipan (pesan ini membalas pesan lain lewat "Balas"/reply).
  // Kembalikan {el, text, author} atau null.
  // Blok kutipan apa pun (termasuk kutipan foto/dokumen yang teksnya tidak
  // terbaca). Dipakai untuk MENGECUALIKAN teks kutipan dari teks utama.
  // Fallback: tombol (role=button) di dalam pembungkus teks yang berisi teks
  // sebelum teks utama; di WA Web itu blok kutipan yang bisa diklik.
  function quoteBlocks(node, copy) {
    const out = qa(node, "quoted");
    if (copy) {
      for (const b of copy.querySelectorAll("[role='button']")) {
        if (!out.some((e) => e.contains(b) || b.contains(e)) &&
            b.querySelector((S().text || []).join(",") || "span")) out.push(b);
      }
    }
    return out;
  }

  function quoteOf(node) {
    const el = q(node, "quoted");
    if (!el) return null;
    const tEl = q(el, "quoted_text");
    const text = tEl ? textOf(tEl).trim() : "";
    // Nama pengirim pesan yang dikutip: teks pendek pertama yang bukan isi kutipan.
    const au = el.querySelector("[data-testid='author']");
    let author = au ? textOf(au).trim() || null : null;
    for (const a of author ? [] : el.querySelectorAll("span[dir='auto'], span[dir='ltr']")) {
      if (tEl && (a === tEl || a.contains(tEl) || tEl.contains(a))) continue;
      const t = textOf(a).trim();
      if (t && t.length <= 60) { author = t; break; }
    }
    return text ? { el, text, author } : null;
  }

  // Elemen teks utama pesan, bukan teks di dalam blok kutipan.
  function mainTextEl(copy, quoteEls) {
    for (const sel of S().text || []) {
      for (const el of copy.querySelectorAll(sel)) {
        if (!quoteEls.some((b) => b.contains(el))) return el;
      }
    }
    return null;
  }

  function extract(node) {
    const id = node.getAttribute("data-id");
    if (!id || !current) return null;
    const key = current + "\u0000" + id;
    if (seen.has(key)) return null;
    const main = q(document, "main");
    if (!main || !main.contains(node)) return null; // abaikan di luar panel chat
    const copy = q(node, "copyable");
    const hasMedia = !!q(node, "media");
    let text = "";
    let pre = null;
    const quote = quoteOf(node);
    if (copy) {
      pre = copy.getAttribute("data-pre-plain-text");
      const blocks = quoteBlocks(node, copy);
      if (quote && !blocks.includes(quote.el)) blocks.push(quote.el);
      const tEl = mainTextEl(copy, blocks);
      text = tEl ? textOf(tEl).trim() : "";
    }
    // Isi belum dirender (atau pesan sistem): jangan tandai "seen", biar
    // ditangkap lagi saat isinya muncul atau di scan berikutnya.
    if (!text && !hasMedia) return null;
    seen.add(key);
    return {
      data_id: id, pre_text: pre, text, has_media: hasMedia,
      chat_name: current, is_group: isGroupChat(), from_me: fromMe(node),
      quoted_text: quote ? quote.text : null, quoted_author: quote ? quote.author : null,
    };
  }

  function collect(root) {
    const out = [];
    const sels = S().message || [];
    // Node yang ditambahkan bisa berupa isi gelembung yang dirender belakangan:
    // naik ke gelembung pesannya.
    let bubble = null;
    for (const s of sels) {
      bubble = root.closest ? root.closest(s) : null;
      if (bubble) break;
    }
    if (bubble) {
      const m = extract(bubble);
      if (m) out.push(m);
    }
    for (const n of qa(root, "message")) {
      const m = extract(n);
      if (m) out.push(m);
    }
    return out;
  }

  // Mengembalikan promise dari Python, supaya scanVisible bisa menunggu
  // sampai batch benar-benar tersimpan.
  function push(batch) {
    if (batch.length && typeof window.__waAgentPush === "function") {
      return window.__waAgentPush(batch);
    }
    return undefined;
  }

  // True kalau elemen TIDAK berada di panel percakapan / kolom tulis pesan.
  function outsideChat(el) {
    if (!el) return false;
    const main = q(document, "main");
    if (main && main.contains(el)) return false;
    return !el.closest("footer");
  }

  const observer = new MutationObserver((mutations) => {
    const batch = [];
    for (const m of mutations) {
      for (const n of m.addedNodes) {
        if (n.nodeType === 1) batch.push(...collect(n));
      }
    }
    push(batch);
  });

  // Cari elemen yang bisa di-scroll di atas daftar pesan (tanpa selector khusus).
  function scrollPanel() {
    const first = qa(document, "message").find((n) => q(document, "main")?.contains(n));
    let el = first ? first.parentElement : null;
    while (el && el !== document.body) {
      const st = getComputedStyle(el);
      if (/(auto|scroll)/.test(st.overflowY) && el.scrollHeight > el.clientHeight) return el;
      el = el.parentElement;
    }
    return null;
  }

  function inComposer(el) {
    const main = q(document, "main");
    return !!el && !!main && main.contains(el) && !!el.closest("footer");
  }

  // Teks pesan keluar (fromMe) terakhir di chat ini, untuk verifikasi kirim.
  // Teks pesan dari akun ini yang paling akhir di chat yang terbuka.
  function lastOutgoingText() {
    const main = q(document, "main");
    if (!main) return null;
    const mine = qa(main, "message").filter((n) => fromMe(n) === true);
    const last = mine.at(-1);
    if (!last) return null;
    const copy = q(last, "copyable");
    const tEl = copy ? q(copy, "text") : null;
    return tEl ? textOf(tEl).trim() : null;
  }

  window.__waAgent = {
    start() {
      observer.observe(document.body, { childList: true, subtree: true });
      return true;
    },
    // Rekam semua pesan yang sedang terlihat, kembalikan semua data-id terlihat.
    async scanVisible() {
      const main = q(document, "main");
      if (!main) return [];
      await push(collect(main));
      return qa(main, "message").map((n) => n.getAttribute("data-id")).filter(Boolean);
    },
    // dir: -1 ke atas, +1 ke bawah. Kembalikan true kalau sudah mentok.
    scroll(dir) {
      const p = scrollPanel();
      if (!p) return true;
      const before = p.scrollTop;
      p.scrollTop = before + dir * p.clientHeight * 0.8;
      return p.scrollTop === before;
    },
    // Judul chat yang punya badge belum dibaca.
    unreadChats() {
      return qa(document, "chat_row")
        .filter((row) => q(row, "unread_badge"))
        // Satu baris bisa punya beberapa span[title] (nama chat, cuplikan pesan):
        // kembalikan semuanya supaya nama grup pasti ikut.
        .flatMap((row) => qa(row, "chat_row_title").map((t) => t.getAttribute("title")))
        .filter(Boolean);
    },
    currentChat: chatName,
    setChat(name) {
      current = name || null;
      return current;
    },
    isGroupChat,
    headerTitles,
    // Untuk `doctor --buka`: struktur DOM pesan tanpa isi teks.
    domProbe() {
      const main = q(document, "main");
      if (!main) return null;
      const short = (v) => (v.length > 70 ? v.slice(0, 70) + "…" : v);
      const jidRe = /@(g\.us|c\.us|lid|s\.whatsapp\.net|newsletter|broadcast)/;
      const mask = (v) => v.replace(/[0-9A-Za-z.\-]+(?=@)/g, "#");
      // Atribut di #main yang mengandung JID (id grup / nomor), nilai disamarkan.
      const jids = {};
      for (const el of main.querySelectorAll("*")) {
        for (const a of el.attributes) {
          if (jidRe.test(a.value)) {
            const k = `${el.tagName.toLowerCase()}[${a.name}] = ${short(mask(a.value))}`;
            jids[k] = (jids[k] || 0) + 1;
          }
        }
      }
      const msgs = qa(main, "message").slice(-4).map((node) => {
        const attrs = {};
        for (const a of node.attributes) {
          attrs[a.name] = a.name === "class" ? a.value.split(/\s+/).length + " class" : short(mask(a.value));
        }
        // Nama atribut data-*/aria-* di dalam gelembung (tanpa nilai, kecuali data-icon).
        const names = new Set();
        const icons = new Set();
        const classes = new Set();
        let up = node;
        const anc = [];
        for (let i = 0; i < 3 && up.parentElement; i++) {
          up = up.parentElement;
          anc.push(up.tagName.toLowerCase() + (up.getAttribute("role") ? `[role=${up.getAttribute("role")}]` : "") +
                   Array.from(up.attributes).filter((a) => a.name.startsWith("data-")).map((a) => `[${a.name}]`).join(""));
        }
        for (const el of node.querySelectorAll("*")) {
          for (const a of el.attributes) {
            if (a.name.startsWith("data-") || a.name.startsWith("aria-") || a.name === "role") names.add(a.name);
            if (a.name === "data-icon") icons.add(a.value);
          }
          for (const c of el.classList) if (/message|msg|in|out|tail/i.test(c) && c.length < 30) classes.add(c);
        }
        for (const c of node.classList) if (/message|msg|in|out|tail/i.test(c) && c.length < 30) classes.add(c);
        return { attrs, ancestors: anc, child_attr_names: [...names].sort(),
                 data_icons: [...icons].sort(), class_hints: [...classes].sort() };
      });
      return { header: headerTitles(), jid_attrs: jids, messages: msgs };
    },
    outsideChat,
    inComposer,
    focusInComposer() {
      return inComposer(document.activeElement);
    },
    textOf,
    lastOutgoingText,
    // Pengaman sebelum mengetik: fokus harus di luar panel chat.
    focusOutsideChat() {
      const el = document.activeElement;
      return !!el && el !== document.body && outsideChat(el);
    },
    // Untuk `doctor`: atribut input/contenteditable di luar panel chat.
    inputCandidates() {
      return Array.from(document.querySelectorAll("input, [contenteditable='true']"))
        .filter((el) => outsideChat(el))
        .map((el) => {
          const idAnc = el.closest("[id]");
          return {
            tag: el.tagName.toLowerCase(),
            type: el.getAttribute("type"),
            role: el.getAttribute("role"),
            aria_label: el.getAttribute("aria-label"),
            placeholder: el.getAttribute("placeholder"),
            data_tab: el.getAttribute("data-tab"),
            ancestor_id: idAnc ? idAnc.id : null,
          };
        });
    },
    // Untuk `doctor --buka`: kerangka HTML satu pesan. Teks diganti panjangnya,
    // nilai atribut tidak dicetak kecuali yang aman (data-icon, role, dir).
    messageSkeleton(which) {
      const main = q(document, "main");
      if (!main) return [];
      const all = qa(main, "message");
      const node = typeof which === "number" ? all.at(which)
        : all.find((n) => n.getAttribute("data-id") === which);
      if (!node) return [];
      const lines = [];
      const keep = new Set(["data-icon", "role", "dir", "data-testid"]);
      const walk = (el, depth) => {
        if (lines.length > 120) return;
        const pad = "  ".repeat(depth);
        if (el.nodeType === 3) {
          const n = el.nodeValue.trim().length;
          if (n) lines.push(`${pad}#teks(${n})`);
          return;
        }
        if (el.nodeType !== 1) return;
        const attrs = Array.from(el.attributes).map((a) => {
          if (a.name === "class") return `class(${a.value.split(/\s+/).length})`;
          if (keep.has(a.name)) return `${a.name}=${a.value.replace(/[0-9A-F]{12,}/g, "…").slice(0, 40)}`;
          return a.name;
        });
        lines.push(`${pad}<${el.tagName.toLowerCase()}${attrs.length ? " " + attrs.join(" ") : ""}>`);
        el.childNodes.forEach((c) => walk(c, depth + 1));
      };
      walk(node, 0);
      return lines;
    },
    // Untuk `doctor --buka`: semua nilai data-testid di dalam pesan + jumlahnya.
    testidSummary() {
      const main = q(document, "main");
      const out = {};
      if (!main) return out;
      for (const node of qa(main, "message")) {
        for (const el of node.querySelectorAll("[data-testid]")) {
          const v = el.getAttribute("data-testid").replace(/[0-9A-F]{12,}/g, "…");
          out[v] = (out[v] || 0) + 1;
        }
      }
      return out;
    },
    // Untuk `doctor --buka`: bentuk pesan terakhir tanpa isi teksnya.
    messageSample(n) {
      const main = q(document, "main");
      if (!main) return [];
      return qa(main, "message").slice(-n).map((node) => {
        const id = node.getAttribute("data-id") || "";
        const copy = q(node, "copyable");
        const tEl = copy ? q(copy, "text") : null;
        const parts = id.split("_");
        return {
          data_id: id,
          data_id_bentuk: parts.map((p, i) => (i === 0 ? p : p.replace(/^[^@]*/, "…"))).join("_"),
          ada_copyable: !!copy,
          pre_text: copy ? copy.getAttribute("data-pre-plain-text") : null,
          panjang_teks: tEl ? textOf(tEl).trim().length : null,
          ada_media: !!q(node, "media"),
          ada_kutipan: !!q(node, "quoted"),
          panjang_kutipan: (() => { const x = quoteOf(node); return x ? x.text.length : null; })(),
          jam: (() => {
            const m = node.querySelector("[data-testid='msg-meta'] span[dir='auto']");
            return m ? m.textContent.trim().slice(0, 8) : null;
          })(),
          dari_saya: fromMe(node),
          ikon: iconsOf(node).filter((i) => /^(tail|msg-)/.test(i)),
        };
      });
    },
    // Untuk `doctor`: jumlah elemen per selector.
    selectorReport() {
      const r = {};
      for (const [k, sels] of Object.entries(S())) {
        r[k] = sels.map((s) => [s, document.querySelectorAll(s).length]);
      }
      return r;
    },
  };
})();
