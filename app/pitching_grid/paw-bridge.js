/* Lets Sean's Pitching Grid page (source/index.html, kept as he wrote it) save
   to PAW. On claude.ai the page stores its data through `claude.use('db')`;
   here that same small interface is backed by PAW's /pitching-grid/api
   routes, so a new version of his page can be dropped in unchanged.

   Only what the page uses is here: collection(name).onSnapshot and
   doc(path).get/set/update for pitchers/<id>, throws/<id> and events/all.
   Changes made by other coaches show up on the next poll (every 15 s). */
(function () {
  var cfg = window.PAW_GRID || {};
  var api = cfg.api || "/pitching-grid/api";
  var subs = {pitchers: [], throws: [], events: []};
  var last = {pitchers: null, throws: {}, events: null};
  var data = {pitchers: [], throws: {}, events: {}};

  function err(code, message) { var e = new Error(message || code); e.code = code; return e; }

  function send(path, body) {
    return fetch(api + path, {
      method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRFToken": cfg.csrf || ""},
      body: JSON.stringify(body)
    }).then(function (r) {
      if (r.status === 403) throw err("permission_denied", "View only");
      if (!r.ok) throw err("unavailable", "Not saved");
      return r.json();
    });
  }

  function doc(id, value) { return {id: id, exists: value !== undefined, data: function () { return value; }}; }

  function pitcherDocs() {
    return data.pitchers.map(function (p) {
      return doc(p.id, {name: p.name, group: p.group, order: p.order, hidden: p.hidden});
    });
  }

  function emit(name, docs, changes) {
    var snap = {docs: docs, metadata: {fromCache: false},
                docChanges: changes ? function () { return changes; } : undefined};
    subs[name].forEach(function (s) { try { s.next(snap); } catch (e) { console.error(e); } });
  }

  // Each collection's listeners hear only real changes, like the page's
  // own storage does: a re-render on every poll would wipe a cell mid-typing.
  function publish(first) {
    var pj = JSON.stringify(data.pitchers);
    if (first || pj !== last.pitchers) { last.pitchers = pj; emit("pitchers", pitcherDocs()); }
    var ej = JSON.stringify(data.events);
    if (first || ej !== last.events) { last.events = ej; emit("events", [doc("all", {d: data.events})]); }
    var changes = [];
    Object.keys(data.throws).forEach(function (id) {
      var tj = JSON.stringify(data.throws[id]);
      if (first || tj !== last.throws[id]) {
        last.throws[id] = tj;
        changes.push({type: "modified", doc: doc(id, {d: data.throws[id]})});
      }
    });
    Object.keys(last.throws).forEach(function (id) {
      if (!(id in data.throws)) { delete last.throws[id]; changes.push({type: "removed", doc: doc(id)}); }
    });
    if (first || changes.length) {
      var all = Object.keys(data.throws).map(function (id) { return doc(id, {d: data.throws[id]}); });
      subs.throws.forEach(function (s) {
        try { s.next({docs: all, metadata: {fromCache: false}, docChanges: function () { return changes; }}); }
        catch (e) { console.error(e); }
      });
    }
  }

  var loaded = null, ready = false;
  function poll(first) {
    return fetch(api + "/state", {credentials: "same-origin"}).then(function (r) {
      if (!r.ok) throw err("unavailable", "Could not load");
      return r.json();
    }).then(function (s) {
      data = {pitchers: s.pitchers || [], throws: s.throws || {}, events: s.events || {}};
      cfg.can_write = !!s.can_write;
      ready = true;
      publish(first);
    }).catch(function (e) {
      if (first) Object.keys(subs).forEach(function (n) { subs[n].forEach(function (s) { s.error && s.error(e); }); });
    });
  }
  function start() {
    if (!loaded) {
      loaded = poll(true);
      setInterval(function () { if (!document.hidden) poll(false); }, 15000);
    }
    return loaded;
  }

  var db = {
    collection: function (name) {
      return {onSnapshot: function (next, error) {
        if (!subs[name]) return function () {};
        subs[name].push({next: next, error: error});
        if (ready) {
          // Subscribed after the first load: hear the current state now.
          if (name === "pitchers") emit("pitchers", pitcherDocs());
          else if (name === "events") emit("events", [doc("all", {d: data.events})]);
          else {
            var all = Object.keys(data.throws).map(function (id) { return doc(id, {d: data.throws[id]}); });
            next({docs: all, metadata: {fromCache: false},
                  docChanges: function () { return all.map(function (d) { return {type: "modified", doc: d}; }); }});
          }
        } else {
          start();
        }
        return function () {};
      }};
    },
    doc: function (path) {
      var parts = String(path).split("/"), kind = parts[0], id = parts.slice(1).join("/");
      function write(obj) {
        if (kind === "throws") {
          var d = (obj && obj.d) || {};
          if (!Object.keys(d).length) return Promise.resolve();
          return send("/throws", {id: id, d: d}).then(function () {
            var row = data.throws[id] = data.throws[id] || {};
            Object.keys(d).forEach(function (k) { if (d[k]) row[k] = d[k]; else delete row[k]; });
            last.throws[id] = JSON.stringify(row);
          });
        }
        if (kind === "events") {
          var ev = (obj && obj.d) || {};
          return send("/events", {d: ev}).then(function () {
            Object.keys(ev).forEach(function (k) { if (ev[k]) data.events[k] = ev[k]; else delete data.events[k]; });
            last.events = JSON.stringify(data.events);
          });
        }
        if (kind === "pitchers") {
          return send("/pitchers", Object.assign({id: id}, obj || {})).then(function (saved) {
            var i = data.pitchers.findIndex(function (p) { return p.id === id; });
            if (i < 0) data.pitchers.push(saved); else data.pitchers[i] = saved;
            last.pitchers = JSON.stringify(data.pitchers);
            emit("pitchers", pitcherDocs());
          });
        }
        return Promise.reject(err("invalid_argument", "Unknown document"));
      }
      return {
        get: function () {
          var v;
          if (kind === "throws" && data.throws[id]) v = {d: data.throws[id]};
          if (kind === "events") v = {d: data.events};
          return Promise.resolve(doc(id, v));
        },
        set: write,
        update: write
      };
    }
  };

  // A way back to PAW, in the page's own button style.
  document.addEventListener("DOMContentLoaded", function () {
    var h = document.querySelector("header");
    if (!h || !cfg.back) return;
    var a = document.createElement("a");
    a.className = "btn"; a.href = cfg.back; a.textContent = "← Pitching";
    a.style.cssText = "text-decoration:none;display:inline-flex;align-items:center";
    h.insertBefore(a, h.firstChild);
  });

  var user = {can: function (what) { return Promise.resolve(what === "data.write" ? !!cfg.can_write : false); }};
  window.claude = {use: function (what) {
    return Promise.resolve(what === "db" ? db : what === "user" ? user : null);
  }};
})();
