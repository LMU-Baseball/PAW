(function () {
  "use strict";
  const cfg = JSON.parse(document.getElementById("forge-config").textContent);
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  const state = { channels: [], channel: null, posts: new Map(), lastId: 0, season: cfg.season,
                  filter: "", uploads: 0, videoEls: new Map(), since: null, editing: null };
  const POLL_MS = 15000;
  const PARALLEL_PARTS = 3;
  const PART_RETRIES = 4;
  const TS_RE = /\b(\d{1,2}):([0-5]\d)\b/g;

  function api(path, opts = {}) {
    const headers = { "X-CSRFToken": cfg.csrf };
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    return fetch(path, { method: opts.method || "GET", headers, credentials: "same-origin",
                         body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined })
      .then(async (r) => {
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || `Something went wrong (${r.status}).`);
        return data;
      });
  }

  // ---------- emoji picker ----------
  // One floating picker on <body>, outside the feed, so a poll re-rendering
  // the feed doesn't close it mid-pick.
  let picker = null;

  function closePicker() {
    if (!picker) return;
    picker.remove();
    picker = null;
    document.removeEventListener("pointerdown", onOutside, true);
    document.removeEventListener("keydown", onPickerKey, true);
  }

  function onOutside(e) {
    if (picker && !picker.contains(e.target) && !(picker.anchor && picker.anchor.contains(e.target))) closePicker();
  }

  function onPickerKey(e) {
    if (e.key === "Escape") { e.preventDefault(); closePicker(); }
  }

  function openPicker(anchor, onPick) {
    const reopen = picker && picker.anchor === anchor;
    closePicker();
    if (reopen) return;
    picker = el("div", "forge-picker");
    picker.anchor = anchor;
    picker.setAttribute("role", "dialog");
    picker.setAttribute("aria-label", "Pick an emoji");
    for (const emoji of cfg.emojis) {
      const b = el("button", null, emoji);
      b.type = "button";
      b.addEventListener("click", () => { closePicker(); onPick(emoji); });
      picker.appendChild(b);
    }
    document.body.appendChild(picker);
    const r = anchor.getBoundingClientRect();
    const w = picker.offsetWidth, h = picker.offsetHeight;
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    const below = r.bottom + 4 + h <= window.innerHeight - 8;
    picker.style.left = `${left}px`;
    picker.style.top = `${below ? r.bottom + 4 : Math.max(8, r.top - h - 4)}px`;
    document.addEventListener("pointerdown", onOutside, true);
    document.addEventListener("keydown", onPickerKey, true);
  }

  // A smiley button that drops the picked emoji into `ta` at the cursor.
  function emojiButton(ta) {
    const b = el("button", "forge-emoji-btn", "🙂");
    b.type = "button";
    b.title = "Add an emoji";
    b.setAttribute("aria-label", "Add an emoji");
    b.addEventListener("click", () => openPicker(b, (emoji) => {
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      ta.setRangeText(emoji, start, end, "end");
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      ta.focus();
    }));
    return b;
  }

  function react(postId, emoji) {
    api(`/forge/api/posts/${postId}/reactions`, { method: "POST", body: { emoji } })
      .then((d) => { addPosts([d.post]); renderFeed(); })
      .catch((e) => alertNote(e.message));
  }

  function canPost() { return !!(state.channel && state.channel.can_post); }

  function reactionsRow(post) {
    const row = el("div", "fr");
    if (post.deleted || !post.reactions || !post.reactions.length) return row;
    for (const r of post.reactions) {
      const chip = el("button", "fr-chip" + (r.mine ? " mine" : ""));
      chip.type = "button";
      chip.title = `${r.names.join(", ")} reacted with ${r.emoji}`;
      chip.setAttribute("aria-pressed", r.mine ? "true" : "false");
      chip.appendChild(el("span", "e", r.emoji));
      chip.appendChild(el("span", "n", String(r.count)));
      if (canPost()) chip.addEventListener("click", () => react(post.id, r.emoji));
      else chip.disabled = true;
      row.appendChild(chip);
    }
    if (!canPost()) return row;
    const add = el("button", "fr-chip fr-add", "+");
    add.type = "button";
    add.title = "Add a reaction";
    add.setAttribute("aria-label", "Add a reaction");
    add.addEventListener("click", () => openPicker(add, (emoji) => react(post.id, emoji)));
    row.appendChild(add);
    return row;
  }

  // ---------- channel list ----------
  function renderChannels() {
    const list = $("forge-list");
    list.textContent = "";
    const q = state.filter.toLowerCase();
    const shown = state.channels.filter((c) => !q || c.name.toLowerCase().includes(q));
    for (const c of shown) {
      const b = el("button", "forge-chan");
      b.type = "button";
      if (state.channel && state.channel.id === c.id) b.classList.add("active");
      if (c.unread) b.classList.add("unread");
      if (c.sandbox) {
        b.classList.add("sandbox");
        b.title = "Only coaches can see this channel. Use it to try uploads.";
      }
      const nm = el("span", "nm", c.name);
      if (c.mine) nm.appendChild(el("span", "you", "(you)"));
      if (c.sandbox) nm.appendChild(el("span", "you", "· coaches only"));
      b.appendChild(nm);
      if (c.unread) b.appendChild(el("span", "forge-badge", String(c.unread)));
      b.addEventListener("click", () => openChannel(c.id));
      list.appendChild(b);
    }
    if (!shown.length) list.appendChild(el("p", "forge-empty",
      state.group === "recruits" && !q ? "No recruits have signed up yet." : "No pitchers match."));
  }

  function loadChannels() {
    const group = state.group || "team";
    return api(`/forge/api/channels?group=${group}`).then((d) => {
      if ((state.group || "team") !== group) return;
      state.channels = d.channels;
      const opt = document.querySelector('#forge-group option[value="recruits"]');
      if (opt) opt.textContent = d.recruit_unread ? `Recruits (${d.recruit_unread})` : "Recruits";
      if (state.channel) {
        const c = state.channels.find((x) => x.id === state.channel.id);
        if (c) c.unread = 0;
      }
      renderChannels();
    }).catch(() => {});
  }

  // ---------- feed ----------
  function initials(name) {
    return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((s) => s[0].toUpperCase()).join("");
  }

  // Day dividers carry the date, so a post shows only its time unless it's a
  // reply written on a different day than the post it answers.
  function fmtTime(iso, refIso) {
    const d = new Date(iso);
    const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (!refIso || d.toDateString() === new Date(refIso).toDateString()) return time;
    return d.toLocaleDateString([], { month: "short", day: "numeric" }) + " · " + time;
  }

  function dayLabel(iso) {
    const d = new Date(iso);
    const today = new Date();
    const yesterday = new Date(today);
    yesterday.setDate(today.getDate() - 1);
    if (d.toDateString() === today.toDateString()) return "Today";
    if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
    const opts = { weekday: "long", month: "long", day: "numeric" };
    if (d.getFullYear() !== today.getFullYear()) opts.year = "numeric";
    return d.toLocaleDateString([], opts);
  }

  function fmtClock(sec) {
    const s = Math.max(0, Math.floor(sec));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  // Message text with "m:ss" turned into seek links when the post has a video.
  function textNode(body, video) {
    const p = el("div", "fp-text");
    if (!video) { p.textContent = body; return p; }
    let last = 0;
    body.replace(TS_RE, (m, mm, ss, idx) => {
      p.appendChild(document.createTextNode(body.slice(last, idx)));
      const a = el("span", "ts", m);
      a.setAttribute("role", "button");
      a.tabIndex = 0;
      const seek = () => {
        const v = video();
        if (v) { v.currentTime = Number(mm) * 60 + Number(ss); v.play().catch(() => {}); v.scrollIntoView({ block: "center", behavior: "smooth" }); }
      };
      a.addEventListener("click", seek);
      a.addEventListener("keydown", (e) => { if (e.key === "Enter") seek(); });
      p.appendChild(a);
      last = idx + m.length;
    });
    p.appendChild(document.createTextNode(body.slice(last)));
    return p;
  }

  function postNode(post, videoGetter, refIso) {
    const row = el("div", "fp");
    row.dataset.id = post.id;
    row.appendChild(el("div", "fp-av " + (post.author_is_coach ? "coach" : "player"), initials(post.author)));
    const body = el("div", "fp-body");
    const meta = el("div", "fp-meta");
    meta.appendChild(el("strong", null, post.author));
    if (post.author_is_coach) meta.appendChild(el("span", "tag", "COACH"));
    meta.appendChild(document.createTextNode(fmtTime(post.created_at, refIso)));
    if (post.edited) meta.appendChild(el("span", "fp-edited", "(edited)"));
    const editing = state.editing && state.editing.id === post.id;
    if (!post.deleted && canPost()) {
      const rb = el("button", "fp-del fp-react", "React");
      rb.type = "button";
      rb.addEventListener("click", () => openPicker(rb, (emoji) => react(post.id, emoji)));
      meta.appendChild(rb);
    }
    if (post.can_edit && !editing) {
      const ed = el("button", "fp-del", "Edit");
      ed.type = "button";
      ed.addEventListener("click", () => {
        state.editing = { id: post.id, text: post.body, focus: true };
        renderFeed();
      });
      meta.appendChild(ed);
    }
    if (post.can_delete) {
      const del = el("button", "fp-del", "Delete");
      del.type = "button";
      del.addEventListener("click", () => deletePost(post.id));
      meta.appendChild(del);
    }
    body.appendChild(meta);
    if (post.deleted) {
      body.appendChild(el("div", "fp-text deleted", "Message deleted"));
    } else if (editing) {
      body.appendChild(editBox(post));
    } else if (post.body) {
      body.appendChild(textNode(post.body, videoGetter));
    }
    row.appendChild(body);
    return { row, body };
  }

  function editBox(post) {
    const box = el("div", "fc-box fp-edit");
    const ta = el("textarea");
    ta.maxLength = 4000;
    ta.value = state.editing.text;
    ta.addEventListener("input", () => { if (state.editing) state.editing.text = ta.value; });
    const save = el("button", "btn", "Save");
    save.type = "button";
    const cancel = el("button", "btn ghost", "Cancel");
    cancel.type = "button";
    const stop = () => { state.editing = null; renderFeed(); };
    const go = () => {
      save.disabled = true;
      api(`/forge/api/posts/${post.id}`, { method: "PATCH", body: { body: ta.value } })
        .then((d) => { state.editing = null; addPosts([d.post]); renderFeed(); })
        .catch((e) => { alertNote(e.message); save.disabled = false; });
    };
    save.addEventListener("click", go);
    cancel.addEventListener("click", stop);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); }
      if (e.key === "Escape") { e.preventDefault(); stop(); }
    });
    box.appendChild(ta);
    box.appendChild(emojiButton(ta));
    box.appendChild(save);
    box.appendChild(cancel);
    return box;
  }

  function videoBlock(post) {
    const v = post.video;
    const wrap = el("div", "fv");
    if (v.status === "ready") {
      // Reused across re-renders so a poll never restarts a video mid-watch.
      let video = state.videoEls.get(v.id);
      if (!video) {
        video = el("video");
        video.controls = true;
        video.preload = "none";
        video.playsInline = true;
        video.poster = `/forge/video/${v.id}/thumb`;
        video.src = `/forge/video/${v.id}/play`;
        state.videoEls.set(v.id, video);
      }
      wrap.appendChild(video);
      const tools = el("div", "fv-tools");
      if (v.duration_sec) tools.appendChild(el("span", null, fmtClock(v.duration_sec)));
      if (v.muted) tools.appendChild(el("span", null, "No audio"));
      wrap.appendChild(tools);
      return { wrap, video, tools };
    }
    const msg = v.status === "failed"
      ? "This video couldn't be processed" + (v.error && v.error !== "cancelled" ? ` (${v.error})` : "") + "."
      : v.status === "uploading" ? "Uploading…" : "Processing video… it'll appear here in a few minutes.";
    wrap.appendChild(el("div", "fv-status" + (v.status === "failed" ? " failed" : ""), msg));
    return { wrap, video: null, tools: null };
  }

  function fmtSize(bytes) {
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(bytes >= 10485760 ? 0 : 1) + " MB";
    return Math.max(1, Math.round(bytes / 1024)) + " KB";
  }

  function fileBlock(f) {
    const wrap = el("div", "ff");
    if (f.tag === "uplift") wrap.appendChild(el("div", "ff-tag", "Uplift report"));
    const url = `/forge/file/${f.id}`;
    if (f.kind === "image") {
      const a = el("a", "ff-img");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener";
      const img = el("img");
      img.src = url;
      img.alt = f.name;
      img.loading = "lazy";
      a.appendChild(img);
      wrap.appendChild(a);
    } else {
      const a = el("a", "ff-card");
      a.href = f.kind === "pdf" ? url : `${url}?download=1`;
      if (f.kind === "pdf") { a.target = "_blank"; a.rel = "noopener"; }
      const ext = (f.name.split(".").pop() || "").slice(0, 4).toUpperCase();
      a.appendChild(el("div", "ff-icon" + (f.kind === "pdf" ? " pdf" : ""),
                       f.kind === "pdf" ? "PDF" : (f.name.includes(".") ? ext : "FILE")));
      const info = el("div", "ff-info");
      info.appendChild(el("div", "ff-name", f.name));
      if (f.size) info.appendChild(el("div", "ff-size", fmtSize(f.size)));
      a.appendChild(info);
      wrap.appendChild(a);
    }
    if (f.kind !== "file") {
      const tools = el("div", "ff-tools");
      const dl = el("a", null, "Download");
      dl.href = `${url}?download=1`;
      tools.appendChild(dl);
      wrap.appendChild(tools);
    }
    return wrap;
  }

  function renderFeed() {
    const feed = $("forge-feed");
    const atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 80;
    const scrollTop = feed.scrollTop;
    const drafts = new Map();
    let focusedParent = null;
    const editTa = feed.querySelector(".fp-edit textarea");
    if (state.editing && editTa && document.activeElement === editTa) state.editing.focus = true;
    feed.querySelectorAll(".fc-box").forEach((box) => {
      const ta = box.querySelector("textarea");
      drafts.set(Number(box.dataset.parent), ta.value);
      if (document.activeElement === ta) focusedParent = Number(box.dataset.parent);
    });
    feed.textContent = "";
    const all = [...state.posts.values()].sort((a, b) => a.id - b.id);
    const upliftOnly = state.show === "uplift";
    const tops = all.filter((p) => !p.parent_id &&
      (!upliftOnly || (p.file && p.file.tag === "uplift" && !p.deleted)));
    const kids = new Map();
    for (const p of all) if (p.parent_id) {
      if (!kids.has(p.parent_id)) kids.set(p.parent_id, []);
      kids.get(p.parent_id).push(p);
    }
    const ch = state.channel || {};
    if (ch.name && ch.joined === false) {
      feed.appendChild(el("p", "forge-empty",
        `${ch.name}'s account is turned off, so they can't post here right now.`));
    } else if (!tops.length && upliftOnly) {
      feed.appendChild(el("p", "forge-empty", "No Uplift reports this season yet."));
    } else if (!tops.length) {
      feed.appendChild(el("p", "forge-empty", ch.mine
        ? "This is your channel. Upload a bullpen or send the coaches a message."
        : "Nothing here yet for this season."));
    }
    let lastDay = null;
    for (const post of tops) {
      const day = new Date(post.created_at).toDateString();
      if (day !== lastDay) {
        lastDay = day;
        const sep = el("div", "forge-day");
        sep.appendChild(el("span", null, dayLabel(post.created_at)));
        feed.appendChild(sep);
      }
      let videoEl = null;
      const getVideo = () => videoEl;
      const { row, body } = postNode(post, post.video ? getVideo : null);
      if (post.video) {
        const vb = videoBlock(post);
        videoEl = vb.video;
        body.appendChild(vb.wrap);
        if (vb.tools && canPost()) {
          const stamp = el("button", null, "+ Comment at current time");
          stamp.type = "button";
          stamp.addEventListener("click", () => openReply(body, post.id, fmtClock(videoEl.currentTime) + " "));
          vb.tools.appendChild(stamp);
        }
      }
      if (post.file) body.appendChild(fileBlock(post.file));
      body.appendChild(reactionsRow(post));
      const thread = el("div", "fc");
      for (const c of kids.get(post.id) || []) {
        const kid = postNode(c, post.video ? getVideo : null, post.created_at);
        kid.body.appendChild(reactionsRow(c));
        thread.appendChild(kid.row);
      }
      if (!post.deleted && canPost()) {
        const reply = el("button", "fc-reply", "Reply");
        reply.type = "button";
        reply.addEventListener("click", () => openReply(body, post.id, ""));
        thread.appendChild(reply);
      }
      body.appendChild(thread);
      feed.appendChild(row);
    }
    for (const [parentId, text] of drafts) {
      const row = feed.querySelector(`.fp[data-id="${parentId}"] > .fp-body`);
      if (row) openReply(row, parentId, "", text, parentId === focusedParent);
    }
    const ed = feed.querySelector(".fp-edit textarea");
    if (ed && state.editing && state.editing.focus) {
      state.editing.focus = false;
      ed.focus({ preventScroll: true });
      ed.setSelectionRange(ed.value.length, ed.value.length);
    }
    if (atBottom || state.scrollToEnd) { feed.scrollTop = feed.scrollHeight; state.scrollToEnd = false; }
    else feed.scrollTop = scrollTop;
  }

  function openReply(body, parentId, prefill, draft, focus = true) {
    let box = body.querySelector(":scope > .fc > .fc-box");
    if (!box) {
      box = el("div", "fc-box");
      box.dataset.parent = parentId;
      const ta = el("textarea");
      ta.placeholder = "Reply… (type 2:31 to link a moment in the video)";
      ta.maxLength = 4000;
      const send = el("button", "btn", "Reply");
      send.type = "button";
      const go = () => {
        const text = ta.value.trim();
        if (!text) return;
        send.disabled = true;
        api(`/forge/api/channels/${state.channel.id}/posts`, { method: "POST", body: { body: text, parent_id: parentId } })
          .then((d) => { box.remove(); addPosts([d.post]); renderFeed(); })
          .catch((e) => { alertNote(e.message); send.disabled = false; });
      };
      send.addEventListener("click", go);
      ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } });
      box.appendChild(ta);
      box.appendChild(emojiButton(ta));
      box.appendChild(send);
      body.querySelector(":scope > .fc").appendChild(box);
    }
    const ta = box.querySelector("textarea");
    if (draft) ta.value = draft;
    if (prefill) ta.value = prefill + ta.value;
    if (focus) {
      ta.focus({ preventScroll: !prefill });
      ta.setSelectionRange(ta.value.length, ta.value.length);
    }
  }

  function addPosts(posts) {
    for (const p of posts) {
      state.posts.set(p.id, p);
      if (p.id > state.lastId) state.lastId = p.id;
    }
  }

  function alertNote(msg) {
    const n = $("forge-note");
    n.textContent = msg;
    n.style.color = "var(--crimson)";
    clearTimeout(alertNote.t);
    alertNote.t = setTimeout(() => { n.textContent = ""; n.style.color = ""; }, 6000);
  }

  function openChannel(id) {
    closePicker();
    state.channel = { id };
    state.posts = new Map();
    state.videoEls = new Map();
    state.lastId = 0;
    state.since = null;
    state.editing = null;
    state.season = cfg.season;
    $("forge").classList.add("open");
    $("forge-compose").hidden = true;
    $("forge-feed").textContent = "";
    $("forge-feed").appendChild(el("p", "forge-empty", "Loading…"));
    const c = state.channels.find((x) => x.id === id);
    if (c) { c.unread = 0; $("forge-title").textContent = c.name; }
    renderChannels();
    try { history.replaceState(null, "", `#${id}`); } catch (e) { /* ignore */ }
    loadPosts(true);
  }

  function loadPosts(full) {
    if (!state.channel) return Promise.resolve();
    const id = state.channel.id;
    const pending = [...state.posts.values()]
      .filter((p) => p.video && (p.video.status === "queued" || p.video.status === "processing"))
      .map((p) => p.video.id);
    const qs = full ? `season=${encodeURIComponent(state.season)}`
                    : `after=${state.lastId}` + (state.since ? `&since=${encodeURIComponent(state.since)}` : "") +
                      (pending.length ? `&videos=${pending.join(",")}` : "");
    return api(`/forge/api/channels/${id}/posts?${qs}`).then((d) => {
      if (!state.channel || state.channel.id !== id) return;
      state.channel = d.channel;
      state.since = d.now;
      $("forge-title").textContent = d.channel.name;
      const sel = $("forge-season");
      if (full) {
        sel.textContent = "";
        for (const s of d.channel.seasons) {
          const o = el("option", null, s);
          o.value = s;
          if (s === state.season) o.selected = true;
          sel.appendChild(o);
        }
        sel.hidden = d.channel.seasons.length < 2;
        state.scrollToEnd = true;
      }
      $("forge-compose").hidden = !d.channel.can_post;
      const ub = $("forge-upload-btn");
      ub.hidden = !(d.channel.can_upload && cfg.uploads_enabled);
      $("forge-note").textContent = d.channel.can_upload && !cfg.uploads_enabled
        ? "Uploads are being set up -- messages work now." : "";
      let changed = false;
      for (const p of state.posts.values()) {
        const v = p.video && d.videos && d.videos[p.video.id];
        if (v && v.status !== p.video.status) { p.video = v; changed = true; }
      }
      if (d.posts.length || full || changed) {
        addPosts(d.posts);
        renderFeed();
      }
      if (d.posts.length || full) api(`/forge/api/channels/${id}/read`, { method: "POST", body: {} }).catch(() => {});
    }).catch((e) => { if (full) { $("forge-feed").textContent = ""; $("forge-feed").appendChild(el("p", "forge-empty", e.message)); } });
  }

  function sendMessage() {
    const ta = $("forge-text");
    const text = ta.value.trim();
    if (!text || !state.channel) return;
    $("forge-send").disabled = true;
    api(`/forge/api/channels/${state.channel.id}/posts`, { method: "POST", body: { body: text } })
      .then((d) => { ta.value = ""; addPosts([d.post]); state.scrollToEnd = true; renderFeed(); })
      .catch((e) => alertNote(e.message))
      .finally(() => { $("forge-send").disabled = false; ta.focus(); });
  }

  function deletePost(id) {
    if (!window.confirm("Delete this message?")) return;
    api(`/forge/api/posts/${id}`, { method: "DELETE" })
      .then(() => { const p = state.posts.get(id); if (p) { p.deleted = true; p.body = ""; p.video = null; p.file = null; p.can_delete = false; } renderFeed(); })
      .catch((e) => alertNote(e.message));
  }

  // ---------- video upload ----------
  function readDuration(file) {
    return new Promise((resolve) => {
      const v = document.createElement("video");
      v.preload = "metadata";
      const url = URL.createObjectURL(file);
      const done = (d) => { URL.revokeObjectURL(url); resolve(d); };
      v.onloadedmetadata = () => done(isFinite(v.duration) ? v.duration : 0);
      v.onerror = () => done(0);
      setTimeout(() => done(0), 8000);
      v.src = url;
    });
  }

  function putPart(url, blob, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", url);
      xhr.upload.onprogress = (e) => onProgress(e.loaded);
      xhr.onload = () => {
        const etag = xhr.getResponseHeader("ETag");
        if (xhr.status >= 200 && xhr.status < 300 && etag) resolve(etag);
        else reject(new Error(`part failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error("network error"));
      xhr.send(blob);
    });
  }

  // Uploads the file's parts straight to S3 (3 at a time, each retried) and
  // returns them in the shape the /complete endpoints expect.
  async function sendParts(start, file, onPct, onRetry, isCancelled) {
    const n = start.urls.length;
    const loaded = new Array(n).fill(0);
    const etags = new Array(n);
    let next = 0;
    const update = () => onPct(Math.min(100, (loaded.reduce((a, b) => a + b, 0) / file.size) * 100));
    const worker = async () => {
      while (!isCancelled() && next < n) {
        const i = next++;
        const blob = file.slice(i * start.part_size, Math.min(file.size, (i + 1) * start.part_size));
        for (let attempt = 1; ; attempt++) {
          try {
            etags[i] = await putPart(start.urls[i], blob, (b) => { loaded[i] = b; update(); });
            loaded[i] = blob.size;
            update();
            break;
          } catch (e) {
            loaded[i] = 0;
            if (attempt >= PART_RETRIES || isCancelled()) throw e;
            onRetry();
            await new Promise((r) => setTimeout(r, 1500 * attempt));
          }
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(PARALLEL_PARTS, n) }, worker));
    return etags.map((etag, i) => ({ n: i + 1, etag }));
  }

  // kind "video" goes through the 720p processing queue; "file" (photo, PDF,
  // anything else) is posted as soon as it lands.
  function startUploadPanel(file, duration, kind = "video") {
    const channelId = state.channel.id;
    const isVideo = kind === "video";
    const api_ = isVideo
      ? { start: `/forge/api/channels/${channelId}/uploads`, item: (id) => `/forge/api/uploads/${id}` }
      : { start: `/forge/api/channels/${channelId}/files`, item: (id) => `/forge/api/files/${id}` };
    const panel = el("div", "fu");
    panel.appendChild(el("div", "fu-name", isVideo
      ? `${file.name} · ${(file.size / 1048576).toFixed(0)} MB` + (duration ? ` · ${fmtClock(duration)}` : "")
      : `${file.name} · ${fmtSize(file.size)}`));
    const note = el("textarea");
    note.placeholder = isVideo
      ? "Add a note for the coaches (what you worked on, what felt off)…"
      : "Add a note (optional)…";
    note.maxLength = 4000;
    panel.appendChild(note);
    const uplift = document.createElement("input");
    if (!isVideo && cfg.is_coach) {
      const upRow = el("label", "fu-mute");
      uplift.type = "checkbox";
      uplift.checked = /uplift/i.test(file.name);
      upRow.appendChild(uplift);
      upRow.appendChild(document.createTextNode(" Uplift report"));
      panel.appendChild(upRow);
    }
    const mute = document.createElement("input");
    if (isVideo) {
      const muteRow = el("label", "fu-mute");
      mute.type = "checkbox";
      muteRow.appendChild(mute);
      muteRow.appendChild(document.createTextNode(" Remove audio"));
      panel.appendChild(muteRow);
    }
    const bar = el("div", "fu-bar");
    const fill = el("div");
    bar.appendChild(fill);
    bar.hidden = true;
    panel.appendChild(bar);
    const msg = el("div", "fu-msg");
    panel.appendChild(msg);
    const actions = el("div", "fu-actions");
    const go = el("button", "btn", "Upload");
    const cancel = el("button", "btn ghost", "Cancel");
    go.type = cancel.type = "button";
    actions.appendChild(go);
    actions.appendChild(cancel);
    panel.appendChild(actions);
    $("forge-uploads").appendChild(panel);
    note.focus();

    let cancelled = false;
    let videoId = null;
    cancel.addEventListener("click", () => {
      cancelled = true;
      if (videoId) api(`${api_.item(videoId)}/abort`, { method: "POST", body: {} }).catch(() => {});
      panel.remove();
    });

    go.addEventListener("click", async () => {
      go.disabled = true;
      note.disabled = true;
      mute.disabled = true;
      uplift.disabled = true;
      bar.hidden = false;
      msg.className = "fu-msg";
      msg.textContent = "Starting upload… keep this page open.";
      state.uploads += 1;
      try {
        const start = await api(api_.start, { method: "POST",
          body: isVideo ? { name: file.name, size: file.size, type: file.type, duration,
                            strip_audio: mute.checked }
                        : { name: file.name, size: file.size, type: file.type,
                            tag: uplift.checked ? "uplift" : null } });
        videoId = isVideo ? start.video_id : start.file_id;
        const parts = await sendParts(start, file, (pct) => {
          fill.style.width = pct.toFixed(1) + "%";
          msg.textContent = `Uploading… ${pct.toFixed(0)}% — keep this page open.`;
        }, () => { msg.textContent = "Connection hiccup — retrying…"; }, () => cancelled);
        if (cancelled) return;
        msg.textContent = "Finishing…";
        const done = await api(`${api_.item(videoId)}/complete`, { method: "POST",
          body: { parts, note: note.value } });
        if (state.channel && state.channel.id === channelId) {
          addPosts([done.post]);
          state.scrollToEnd = true;
          renderFeed();
        }
        panel.remove();
      } catch (e) {
        if (cancelled) return;
        msg.className = "fu-msg err";
        msg.textContent = `Upload failed: ${e.message} Check your connection and try again.`;
        if (videoId) api(`${api_.item(videoId)}/abort`, { method: "POST", body: {} }).catch(() => {});
        videoId = null;
        go.disabled = false;
        go.textContent = "Try again";
        note.disabled = false;
        mute.disabled = false;
        uplift.disabled = false;
      } finally {
        state.uploads -= 1;
      }
    });
  }

  async function startVideo(file) {
    if (file.size > cfg.max_bytes) return alertNote("That video is over 4 GB. Trim it in Photos and try again.");
    const duration = await readDuration(file);
    if (duration > cfg.max_duration + 30) return alertNote("Videos can be up to 20 minutes. Trim it in Photos and try again.");
    startUploadPanel(file, duration);
  }

  // One Upload button for everything: videos take the video path (720p +
  // in-feed player), anything else is posted as a file.
  function onFilesChosen() {
    const input = $("forge-file");
    const files = [...(input.files || [])];
    input.value = "";
    if (!state.channel) return;
    for (const file of files) {
      if (!file.size) { alertNote(`${file.name} is empty.`); continue; }
      if ((file.type || "").startsWith("video/")) { startVideo(file); continue; }
      if (file.size > cfg.max_file_bytes) { alertNote(`${file.name} is over 500 MB.`); continue; }
      startUploadPanel(file, 0, "file");
    }
  }

  // ---------- "do you pitch?" for accounts made before sign-up asked ----------
  function renderAsk() {
    const box = $("forge-claim");
    if (!cfg.ask_player_type) return;
    box.hidden = false;
    box.appendChild(el("strong", null, "Do you pitch?"));
    box.appendChild(el("p", null, "Pitchers get their own channel here for bullpen video."));
    const type = el("select");
    for (const [v, t] of [["", "Choose…"], ["position", "Position player"], ["pitcher", "Pitcher"], ["both", "Both"]]) {
      const o = el("option", null, t); o.value = v; type.appendChild(o);
    }
    const save = el("button", "btn", "Save");
    save.type = "button";
    const err = el("div", "err");
    save.addEventListener("click", () => {
      if (!type.value) { err.textContent = "Pick position player, pitcher, or both."; return; }
      save.disabled = true;
      api("/forge/api/player-type", { method: "POST", body: { player_type: type.value } })
        .then((d) => { location.hash = d.channel_id ? String(d.channel_id) : ""; location.reload(); })
        .catch((e) => { err.textContent = e.message; save.disabled = false; });
    });
    box.appendChild(type);
    box.appendChild(save);
    box.appendChild(err);
  }

  // ---------- wiring ----------
  renderAsk();
  $("forge-text").after(emojiButton($("forge-text")));
  $("forge-feed").addEventListener("scroll", closePicker, { passive: true });
  if ($("forge-search")) $("forge-search").addEventListener("input", (e) => { state.filter = e.target.value; renderChannels(); });
  if ($("forge-group")) $("forge-group").addEventListener("change", (e) => {
    state.group = e.target.value;
    state.channels = [];
    state.channel = null;
    $("forge").classList.remove("open");
    $("forge-compose").hidden = true;
    $("forge-title").textContent = e.target.value === "recruits" ? "Pick a recruit" : "Pick a pitcher";
    $("forge-feed").textContent = "";
    renderChannels();
    loadChannels();
  });
  $("forge-send").addEventListener("click", sendMessage);
  $("forge-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  });
  $("forge-upload-btn").addEventListener("click", () => $("forge-file").click());
  $("forge-file").addEventListener("change", onFilesChosen);
  $("forge-back").addEventListener("click", () => { $("forge").classList.remove("open"); state.channel = null; renderChannels(); loadChannels(); });
  $("forge-show").addEventListener("change", (e) => { state.show = e.target.value; renderFeed(); });
  $("forge-season").addEventListener("change", (e) => { state.season = e.target.value; state.posts = new Map(); state.lastId = 0; loadPosts(true); });
  window.addEventListener("beforeunload", (e) => { if (state.uploads > 0) { e.preventDefault(); e.returnValue = ""; } });

  setInterval(() => { if (!document.hidden) loadPosts(false); }, POLL_MS);
  setInterval(() => { if (!document.hidden) loadChannels(); }, POLL_MS * 2);

  loadChannels().then(() => {
    const fromHash = Number((location.hash || "").slice(1));
    const target = state.channels.find((c) => c.id === fromHash) ||
                   (window.innerWidth > 720 && state.channels.find((c) => c.mine));
    if (target) openChannel(target.id);
  });
})();
