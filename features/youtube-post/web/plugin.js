// Post to YouTube, a Recap Studio feature plugin: Settings → YouTube (cards: your Google OAuth client, the channel,
// what's posted with each video), a Posting section in New project, Post to YouTube… at Publish (the video), and Upload to YouTube… in the Shorts tab. The posting
// itself is __init__.py's.
(() => {
  const R = window.RecapStudio;
  if (!R || R.version < 1) return;
  const { api, el } = R;
  const BASE = "/api/plugins/youtube-post";
  const PRIVACY = [["private", "Private", "Only you see it. You make it public in YouTube Studio."],
                   ["unlisted", "Unlisted", "Anyone with the link sees it."],
                   ["public", "Public", "Everyone sees it."]];
  const SHORTS = [["all", "All now", ""],
    ["daily", "One a day", "The next one at the time below, then one each day. Recap Studio has to be open then (or it posts it the next time it is)."]];
  const AUDIT = "Until your Google project passes YouTube's API audit, YouTube keeps videos posted through it private, " +
    "whatever you pick here.";
  const GUIDE = "https://github.com/shivamshukla13jun/maga-recap-plugins/wiki/Connecting-your-YouTube-channel";
  const MORE_NEEDED = "Subtitles and playlists need Also allow playlists and subtitles (Settings → YouTube), then connecting again.";
  const card = (title, chip, ...kids) => el("section", { class: "pk-card" }, el("h3", {}, title, chip), ...kids.filter(Boolean));
  const chip = (text, tone = "") => text ? el("span", { class: `side-chip ${tone}` }, text) : null;
  let account = null;

  // choices as pills (the dialog's and Settings' .pk-pills, or New project's own .np-pills)
  const pills = (name, options, value, onpick, cls = "pk-pills") => el("div", { class: cls }, ...options.map(([id, title]) =>
    el("label", { class: `${cls === "np-pills" ? "" : "pk-pill"}${id === value ? " on" : ""}` },
      el("input", { type: "radio", name, checked: id === value, onchange: () => onpick(id) }), title)));
  const about = (options, value) => { const o = options.find(([id]) => id === value); return o && o[2] ? el("span", { class: "hint" }, o[2]) : null; };

  // Subtitles and the playlist, the same in New project and the dialog (lists: the channel's playlists, or null).
  function extras(c, lists, draw) {
    const pick = el("select", { onchange: (e) => { c.playlist = e.target.value; draw(); } },
      el("option", { value: "" }, "No playlist"),
      el("option", { value: "new" }, "One named after the series (made the first time)"),
      ...(lists || []).map((x) => el("option", { value: x.id }, x.title)));
    pick.value = c.playlist || "";
    if (pick.value !== (c.playlist || "")) pick.append(el("option", { value: c.playlist, selected: true }, "The playlist chosen before"));
    return [
      el("label", { class: "check" }, el("input", { type: "checkbox", checked: !!c.subtitles,
        onchange: (e) => { c.subtitles = e.target.checked; draw(); } }), " Upload its subtitles (its narration, word for word, as English captions)"),
      el("label", { class: "pk-line" }, "Playlist", pick),
      (c.subtitles || c.playlist) && account && !account.more ? el("span", { class: "hint warn" }, MORE_NEEDED) : null,
    ].filter(Boolean);
  }

  async function loadAccount() {
    try { account = await api(`${BASE}/account`); } catch { account = null; }
    return account;
  }

  // ---- Settings → YouTube ----

  R.addSettings("YouTube", async (box) => {
    await loadAccount();
    drawSettings(box);
  });

  function drawSettings(box) {
    if (!account) { box.replaceChildren(el("span", { class: "error" }, "Couldn't reach the plugin.")); return; }
    const a = account, error = el("div", { class: "error" });
    const id = el("input", { placeholder: "Client ID (…apps.googleusercontent.com)", spellcheck: "false", autocomplete: "off" });
    const secret = el("input", { type: "password", placeholder: "Client secret", autocomplete: "new-password" });
    const saveClient = async (client_id, client_secret) => {
      try { account = await api(`${BASE}/client`, { method: "PUT", json: { client_id, client_secret } }); drawSettings(box); }
      catch (e) { error.textContent = e.message; }
    };
    const file = el("input", { type: "file", accept: ".json", hidden: true, onchange: async (e) => {
      const f = e.target.files[0];
      e.target.value = "";
      try {
        const j = JSON.parse(await f.text()), c = j.installed || j.web || {};
        await saveClient(c.client_id || "", c.client_secret || "");
      } catch { error.textContent = "That file isn't a Google OAuth client's JSON."; }
    } });
    const connect = async () => {
      let r;
      try { r = await api(`${BASE}/connect`, { method: "POST" }); } catch (e) { error.textContent = e.message; return; }
      if (r.server && r.url) window.open(r.url, "_blank", "noopener");  // (a server: in this browser, not the server's)
      const wait = async () => {
        await loadAccount();
        drawSettings(box);
        if (account && account.connect.state === "waiting") setTimeout(wait, 2000);
      };
      wait();
    };
    // a server: Google sends the browser to an address on this computer (127.0.0.1) that it can't open; pasted here,
    // it finishes the sign-in on the server
    const pasteBox = () => {
      const address = el("input", { placeholder: "http://127.0.0.1:…/oauth?state=…&code=…", spellcheck: "false" });
      const send = el("button", { type: "button", class: "ghost small", onclick: async () => {
        try { await api(`${BASE}/connect/paste`, { method: "POST", json: { address: address.value } }); }
        catch (e) { error.textContent = e.message; }
        await loadAccount();
        drawSettings(box);
      } }, "Finish connecting");
      return el("div", { class: "pk-card" }, el("span", { class: "hint" }, "Recap Studio runs on a server here, so once you allow it, your " +
        "browser goes to an address starting with http://127.0.0.1 that doesn't open. Copy that whole address from the " +
        "address bar and paste it here:"), el("div", { class: "pk-row" }, address, send));
    };
    const tpl = (key, label, rows) => {
      const t = el("textarea", { rows });
      t.value = a.settings[key];
      t.addEventListener("change", async () => {
        account = await api(`${BASE}/settings`, { method: "PUT", json: { settings: { [key]: t.value } } });
      });
      return el("label", { class: "pk-field" }, label, t);
    };
    const category = el("select", { onchange: async (e) => {
      account = await api(`${BASE}/settings`, { method: "PUT", json: { settings: { category: e.target.value } } });
    } }, ...[["1", "Film & Animation"], ["24", "Entertainment"], ["27", "Education"], ["22", "People & Blogs"]]
      .map(([v, t]) => el("option", { value: v }, t)));
    category.value = a.settings.category;
    const tags = el("input", { value: a.settings.tags, placeholder: "manga recap, manhwa, …", onchange: async (e) => {
      account = await api(`${BASE}/settings`, { method: "PUT", json: { settings: { tags: e.target.value } } });
    } });
    // the copyright note is the app's own saved setting, reused at the end of every description
    const disclaimer = el("textarea", { rows: 7 });
    api("/api/settings").then((s) => { disclaimer.value = s.youtube_disclaimer || ""; });
    disclaimer.addEventListener("change", async () => {
      try { await api("/api/settings", { method: "PUT", json: { youtube_disclaimer: disclaimer.value } }); }
      catch (e) { error.textContent = e.message; }
    });
    const waiting = a.connect.state === "waiting";
    const tone = a.channel ? "ok" : waiting ? "on" : a.connect.state === "error" ? "bad" : "";
    box.replaceChildren(...[
      el("span", { class: "hint" }, "Posts a project's video and Shorts to your channel through YouTube's own API, from Publish " +
        "(Post to YouTube…). Nothing uploads by itself: the post always waits for your preview and Confirm."),
      card("Your Google OAuth client", chip(a.client ? "set" : "needed", a.client ? "ok" : "warn"),
        el("span", { class: "hint" }, "Google lets a program post to your channel only through an OAuth client of your own, made once, for free:"),
        el("ol", { class: "pk-steps" },
          el("li", {}, "In Google Cloud Console (console.cloud.google.com), make a project and turn on the YouTube Data API v3."),
          el("li", {}, "Set up its sign-in (Google Auth Platform, External), then publish it: Audience → Publish app. "
            + "Left in Testing, Google signs you out every 7 days."),
          el("li", {}, "Make an OAuth client of the type Desktop app, then download its JSON or copy its ID and secret here."),
          el("li", {}, "Connect your channel, below: Google's sign-in page opens in your browser.")),
        el("a", { class: "link yt-guide", href: GUIDE, target: "_blank", rel: "noopener" }, "The walkthrough, step by step (opens in your browser)"),
        a.client ? el("span", { class: "hint" }, `OAuth client: ${a.client_id}`) : null,
        el("div", { class: "pk-row" }, id, secret, el("button", { type: "button", class: "ghost small",
          onclick: () => saveClient(id.value, secret.value) }, a.client ? "Replace" : "Save")),
        el("div", { class: "pk-actions" }, el("label", { class: "button-like ghost small" }, "Add the client's JSON file…", file))),
      card("Your channel", chip(a.channel ? "connected" : waiting ? "waiting" : "", tone),
        el("div", { class: "pk-status" }, el("span", { class: `pk-dot ${tone}` }),
          el("span", {}, a.channel ? `Connected: ${a.channel}.` : waiting ? "Waiting for you to sign in, in your browser…"
            : a.connect.state === "error" ? `Not connected: ${a.connect.error}` : "Not connected.")),
        waiting && a.server ? pasteBox() : null,
        a.blocked_until ? el("span", { class: "hint warn" }, `YouTube's daily limit is used up: posting carries on after ${a.blocked_until}.`) : null,
        el("div", { class: "pk-actions" },
          el("button", { type: "button", class: "ghost small", disabled: !a.client || waiting, onclick: connect },
            a.channel ? "Connect another channel" : "Connect your channel"),
          a.channel ? el("button", { type: "button", class: "ghost small danger", onclick: async () => {
            if (!await R.ask("Disconnect the channel?", "Recap Studio's access to it is taken back; nothing on YouTube changes.", { ok: "Disconnect" })) return;
            account = await api(`${BASE}/disconnect`, { method: "POST" });
            drawSettings(box);
          } }, "Disconnect") : null),
        el("label", { class: "check" }, el("input", { type: "checkbox", checked: !!a.settings.more, onchange: async (e) => {
          account = await api(`${BASE}/settings`, { method: "PUT", json: { settings: { more: e.target.checked ? "yes" : "" } } });
          drawSettings(box);
        } }), " Also allow playlists and subtitles"),
        el("span", { class: a.settings.more && a.channel && !a.more ? "hint warn" : "hint" },
          a.settings.more && a.channel && !a.more ? "Connect again (above) to allow them: Google asks you once more."
            : "They need a wider permission: managing your videos, playlists and captions. Google asks for it when you connect.")),
      error,
      card("What's posted with each video", null,
        el("span", { class: "hint warn" }, AUDIT + " YouTube also allows a Google project about 6 uploads a day: the rest go up the next day."),
        tpl("description", "Description ({description}: the one at Publish — the saved series text first, then the episode's, with its chapter timestamps; also {title}, {series}, {chapters}, {part}). " +
          "The copyright note is always added at its end.", 3),
        tpl("shorts_description", "A Short's description", 2),
        el("div", { class: "pk-fields" }, el("label", { class: "pk-field" }, "Category", category),
          el("label", { class: "pk-field" }, "Your channel's tags, after the video's own (comma-separated)", tags))),
      card("Copyright disclaimer", null,
        el("span", { class: "hint" }, "Kept apart from the description and added at the very end of every video's description " +
          "(after the hashtags). Saved once here, reused on all uploads; edit it whenever needed — empty uses the built-in fair-use note."),
        disclaimer)].filter(Boolean));
  }

  // ---- New project: a Posting section ----

  let nc = null;  // the new project's choices
  const fresh = () => ({ when: "off", privacy: "private", subtitles: false, playlist: "" });
  R.on("new-project-open", () => { nc = fresh(); loadAccount(); });
  R.addNewProjectPage({ id: "youtube-post", title: "Posting to YouTube", render: ({ body, state }) => {
    nc = nc || fresh();
    const s = state.settings || {};
    const draw = () => state.redraw();
    const WHEN = [["off", "Don't post it", "Post to YouTube… at Publish posts it when you say."],
      ["auto", "Tell me when it's ready to post", "As soon as Make the recap (or Render video) finishes, Post to YouTube… " +
        "shows it ready for you — nothing uploads by itself: you always see the post's preview and confirm it."]];
    body.append(...[
      el("span", { class: "field-head" }, "When its video is made"),
      pills("yt-when", WHEN, nc.when, (v) => { nc.when = v; draw(); }, "np-pills"),
      about(WHEN, nc.when)].filter(Boolean));
    if (nc.when === "auto") {
      body.append(...[
        account && !account.channel ? el("span", { class: "hint warn" }, "No channel is connected yet: Settings → YouTube. " +
          "It posts once one is.") : null,
        account && account.channel ? el("span", { class: "hint" }, `To ${account.channel}.`) : null,
        el("span", { class: "field-head" }, "Who sees it"),
        pills("yt-privacy", PRIVACY, nc.privacy, (v) => { nc.privacy = v; draw(); }, "np-pills"),
        about(PRIVACY, nc.privacy),
        el("span", { class: "hint" }, AUDIT),
        s.youtube_safe ? el("span", { class: "hint warn" }, "A YouTube-safe project is for an age-restricted upload: post it as " +
          "Private, set the age restriction in YouTube Studio, then publish it.") : null,
        el("span", { class: "field-head" }, "Also"),
        ...extras(nc, null, draw)].filter(Boolean));
    }
  } });
  R.on("project-created", async ({ project }) => {
    const choice = nc;
    nc = null;
    if (choice && choice.when === "auto") {
      await api(`${BASE}/projects/${project.id}`, { method: "PUT", json: { choice } });
    }
  });

  // ---- Publish: Post to YouTube… ----

  const dlg = el("dialog", { class: "wide-dialog yt-dialog" });
  const body = el("div", { class: "setup-body" }), actions = el("div", { class: "import-actions" });
  dlg.append(el("form", { method: "dialog", class: "import-form", novalidate: true },
    el("div", { class: "setup-head" }, el("h2", {}, "Post to YouTube")), body, actions));
  document.body.append(dlg);
  let st = null, c = null, again = false, lists = null, pv = null;
  const STATE = { posted: "Posted", changed: "Made again since it was posted", new: "Not posted yet",
                  waiting: "Waiting to go up" };
  const stateTone = (it) => it.state === "posted" ? "ok" : it.state === "changed" || it.state === "waiting" ? "warn" : "";

  // at Publish (apps from 0.4.3), else with the video's buttons
  R.addButton(R.places && R.places.includes("publish") ? "publish" : "video", "Post to YouTube…", async () => {
    const p = R.current();
    if (!p) return;
    try { st = await api(`${BASE}/projects/${p.id}`); } catch (e) { return R.notify(e.message); }
    c = { ...st.choice };
    again = false;
    pv = null;
    await loadAccount();
    drawPost();
    dlg.showModal();
    if (st.channel && lists === null) {  // the channel's playlists, for the choice
      try { lists = (await api(`${BASE}/playlists`)).playlists; } catch { lists = []; }
      if (dlg.open && !pv) drawPost();
    }
  }, { title: "Post this project's video to your YouTube channel — after its preview. Its Shorts are uploaded from the Shorts tab" });

  const save = async () => {  // the project's choices; the series text is the app's own field
    st = await api(`${BASE}/projects/${R.current().id}`, { method: "PUT", json: { choice: c } });
  };

  function drawPost() {
    const p = R.current(), draw = drawPost;
    pv = null;
    const changed = st.items.some((it) => it.state === "changed");
    const title = el("input", { value: c.title, placeholder: st.title, oninput: (e) => { c.title = e.target.value; } });
    const desc = el("textarea", { rows: 3, placeholder: `${st.settings.description} (from Settings → YouTube)`, oninput: (e) => { c.description = e.target.value; } });
    desc.value = c.description;
    const series = el("textarea", { rows: 2, value: st.series_desc || "",
      placeholder: "The series' intro — the first block of every video's description (saved at Publish too)",
      onchange: async (e) => {
        try {
          await api(`/api/projects/${p.id}/youtube`, { method: "PATCH", json: { series_desc: e.target.value } });
          st.series_desc = e.target.value;
        } catch (err) { R.notify(err.message); }
      } });
    const tags = el("input", { value: c.tags || "",
      placeholder: "Empty: the video's own tags, then your channel's — text here replaces them for this upload",
      oninput: (e) => { c.tags = e.target.value; } });
    const at = el("input", { type: "datetime-local", value: c.publish_at, disabled: c.privacy !== "private",
      oninput: (e) => { c.publish_at = e.target.value; } });
    const item = (it) => el("div", { class: "pk-item" },
      el("span", { class: "pk-main" }, el("span", { class: "tag" }, "Video"), el("span", { class: "yt-name" }, it.title),
        it.subtitles ? el("span", { class: "tag" }, "subtitles") : null, it.playlist ? el("span", { class: "tag" }, "in the playlist") : null),
      el("span", { class: `pk-state ${stateTone(it)}` }, it.url ? el("a", { href: it.url, target: "_blank", rel: "noopener" }, `${STATE[it.state]} ${it.at || ""}`)
        : STATE[it.state]));
    body.replaceChildren(el("div", { class: "setup-page" }, ...[
      el("span", { class: st.channel ? "hint" : "hint warn" }, st.channel ? `To ${st.channel}.` : "No channel is connected: Settings → YouTube."),
      st.ready ? el("span", { class: "hint warn" }, "Its video was made and is ready: review the preview, then confirm it to post.") : null,
      st.blocked_until ? el("span", { class: "hint warn" }, `YouTube's daily limit is used up: posting carries on after ${st.blocked_until}.`) : null,
      el("div", { class: "pk-cols" },
        el("div", { class: "pk-col" },
          card("The video", null,
            st.items.length ? el("div", { class: "pk-list" }, ...st.items.map(item))
              : el("span", { class: "pk-empty" }, "No video yet: Make the recap renders it.")),
          card("Title and description", null,
            el("label", { class: "pk-field" }, "Title", title),
            el("label", { class: "pk-field" }, "Series description", series),
            el("label", { class: "pk-field" }, "Description", desc),
            el("label", { class: "pk-field" }, "Tags", tags))),
        el("div", { class: "pk-col" },
          card("Who sees it", null,
            pills("yt-privacy2", PRIVACY, c.privacy, (v) => { c.privacy = v; if (v !== "private") c.publish_at = ""; draw(); }),
            about(PRIVACY, c.privacy),
            c.privacy === "private" ? el("label", { class: "pk-line" }, "Make it public at", at, el("span", { class: "muted" }, "(empty: it stays private)")) : null,
            el("span", { class: "hint" }, AUDIT)),
          card("Also", null, ...extras(c, lists, draw),
            el("label", { class: "check" }, el("input", { type: "checkbox", checked: c.when === "auto",
              onchange: (e) => { c.when = e.target.checked ? "auto" : "off"; } }), " Mark it ready when its video is made (nothing uploads by itself — you always confirm it)"),
            changed ? el("label", { class: "check" }, el("input", { type: "checkbox", checked: again, onchange: (e) => { again = e.target.checked; } }),
              " Also post again what was made again since it was posted") : null)))].filter(Boolean)));
    actions.replaceChildren(el("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Close"), el("span", { class: "grow" }),
      el("button", { type: "button", class: "ghost", onclick: async () => {
        try { await save(); dlg.close(); } catch (e) { R.notify(e.message); }
      } }, "Save"),
      el("button", { type: "button", class: "primary", disabled: !st.channel || !st.items.length, onclick: async () => {
        try {
          await save();
          pv = await api(`${BASE}/projects/${p.id}/preview`, { method: "POST", json: { choice: c } });
        } catch (e) { return R.notify(e.message, "No preview"); }
        drawPreview();
      } }, "Review the post →"));
  }

  // the post as YouTube will take it — approve it, or go back and change it. Nothing uploads until Confirm.
  function drawPreview() {
    const p = R.current();
    const first = pv.items[0];
    const title = el("input", { value: c.title || st.title, maxlength: 100,
      oninput: (e) => { c.title = e.target.value; } });
    const desc = el("textarea", { rows: 8, oninput: (e) => { c.description = e.target.value; } });
    desc.value = first ? first.description : "";
    const tags = el("input", { value: first ? (first.tags || []).join(", ") : "",
      oninput: (e) => { c.tags = e.target.value; } });
    const at = el("input", { type: "datetime-local", value: c.publish_at, disabled: c.privacy !== "private",
      oninput: (e) => { c.publish_at = e.target.value; } });
    const room = pv.limits && pv.limits[0];
    const postCard = (it, k) => el("div", { class: "yt-preview" },
      pv.thumbnail ? el("img", { class: "yt-pv-thumb", src: pv.thumbnail, alt: "thumbnail" })
                   : el("div", { class: "yt-pv-thumb yt-pv-none" }, "No thumbnail"),
      el("div", { class: "yt-pv-body" },
        el("div", { class: "yt-pv-title" }, it.title),
        el("div", { class: "yt-pv-meta" }, `${st.channel || "your channel"} · Video · ${c.privacy}` +
          (c.publish_at && c.privacy === "private" ? `, public ${c.publish_at.replace("T", " ")}` : "")),
        k === 0 ? null : el("details", {}, el("summary", {}, "Its description"), el("pre", { class: "yt-pv-desc" }, it.description))));
    body.replaceChildren(el("div", { class: "setup-page" }, ...[
      el("span", { class: "hint" }, `This is what goes to ${st.channel || "your channel"} — check it all, then Confirm, or go back.`),
      st.blocked_until ? el("span", { class: "hint warn" }, `YouTube's daily limit is used up: it would go up after ${st.blocked_until}.`) : null,
      postCard(first, 0),
      pv.items.length > 1 ? el("details", { class: "yt-pv-more" },
        el("summary", {}, `${pv.items.length - 1} more to post (its other parts — the same description text, with their own chapter times)`),
        ...pv.items.slice(1).map(postCard)) : null,
      el("div", { class: "pk-cols" },
        el("div", { class: "pk-col" },
          card("Title", null, el("label", { class: "pk-field" }, "Shown under the video", title),
            el("span", { class: "hint" }, room ? `Title ${room.title[0]}/${room.title[1]} characters.` : "")),
          card("Description", null,
            el("label", { class: "pk-field" }, "As it will be posted — series text first, then the episode's, hashtags and the copyright note", desc),
            el("span", { class: "hint" }, room ? `Description ${room.description[0]}/${room.description[1]} bytes.` : ""))),
        el("div", { class: "pk-col" },
          card("Tags", null, el("label", { class: "pk-field" }, "Comma-separated, as YouTube's box takes them", tags),
            el("span", { class: "hint" }, room ? `Tags ${room.tags[0]}/${room.tags[1]} characters.` : "")),
          card("Who sees it", null,
            pills("yt-privacy3", PRIVACY, c.privacy, (v) => { c.privacy = v; if (v !== "private") c.publish_at = ""; drawPreview(); }),
            c.privacy === "private" ? el("label", { class: "pk-line" }, "Make it public at", at) : null,
            el("span", { class: "hint" }, AUDIT))))].filter(Boolean)));
    actions.replaceChildren(el("button", { type: "button", class: "ghost", onclick: drawPost }, "← Back and change"),
      el("span", { class: "grow" }),
      el("button", { type: "button", class: "primary", onclick: async () => {
        try {
          await save();
          await api(`${BASE}/projects/${p.id}/post`, { method: "POST", json: { again } });
        } catch (e) { return R.notify(e.message, "Not posted"); }
        dlg.close();
        R.reload();
      } }, `Confirm and post${pv.items.length > 1 ? ` ${pv.items.length} videos` : ""}`));
  }

  // ---- the Shorts tab: Upload to YouTube… (what's ticked, after it's all shown here) ----

  if (R.places && R.places.includes("shorts")) {
    const sd = el("dialog", { class: "wide-dialog yt-dialog" });
    const sbody = el("div", { class: "setup-body" }), sacts = el("div", { class: "import-actions" });
    sd.append(el("form", { method: "dialog", class: "import-form", novalidate: true },
      el("div", { class: "setup-head" }, el("h2", {}, "Upload Shorts to YouTube")), sbody, sacts));
    document.body.append(sd);
    let ss = null, sc = null, on = new Set();
    const at = () => `${BASE}/projects/${R.current().id}`;
    const keep = async () => {  // the choices, then the Shorts as they'd go up with them
      const { shorts, daily_at, shorts_title, shorts_privacy, shorts_tags, playlist_shorts } = sc;
      await api(at(), { method: "PUT", json: { choice: { shorts, daily_at, shorts_title, shorts_privacy, shorts_tags, playlist_shorts } } });
      ss = await api(`${at()}/shorts`);
    };

    R.addButton("shorts", "Upload to YouTube…", async () => {
      try { ss = await api(`${at()}/shorts`); } catch (e) { return R.notify(e.message); }
      sc = { ...ss.choice, shorts: ss.choice.shorts === "daily" ? "daily" : "all" };
      on = new Set(ss.items.filter((it) => it.state === "new" || it.state === "waiting").map((it) => it.file));
      drawShorts();
      sd.showModal();
    }, { title: "Upload the Shorts to your YouTube channel: all of them, or the ones you tick" });

    function drawShorts() {
      const picked = ss.items.filter((it) => on.has(it.file)), days = Math.ceil(picked.length / 6);
      const list = el("div", { class: "pk-list yt-shorts" }, ...ss.items.map((it) => el("label", { class: "pk-item" },
        el("span", { class: "pk-main" }, el("input", { type: "checkbox", checked: on.has(it.file), onchange: (e) => {
          if (e.target.checked) on.add(it.file); else on.delete(it.file);
          const top = list.scrollTop;
          drawShorts();
          sbody.querySelector(".yt-shorts").scrollTop = top;
        } }), el("span", { class: "yt-name" }, it.title)),
        el("span", { class: `pk-state ${stateTone(it)}` }, it.state !== "waiting" && it.url
          ? el("a", { href: it.url, target: "_blank", rel: "noopener" }, `${STATE[it.state]} ${it.at || ""}`)
          : it.due ? `Goes up ${it.due}` : STATE[it.state]))));
      const all = (files) => { on = new Set(files); drawShorts(); };
      const title = el("input", { value: sc.shorts_title, placeholder: ss.title, maxlength: 100, onchange: async (e) => {
        sc.shorts_title = e.target.value.trim();
        try { await keep(); drawShorts(); } catch (err) { R.notify(err.message); }
      } });
      const time = el("input", { type: "time", value: sc.daily_at, oninput: (e) => { sc.daily_at = e.target.value; } });
      const tags = el("input", { value: sc.shorts_tags || "", placeholder: "manga recap, action, solo leveling", onchange: async (e) => {
        sc.shorts_tags = e.target.value.trim();
        try { await keep(); drawShorts(); } catch (err) { R.notify(err.message); }
      } });
      const who = PRIVACY.find(([id]) => id === sc.shorts_privacy)[1];
      sbody.replaceChildren(el("div", { class: "setup-page" }, ...[
        el("span", { class: ss.channel ? "hint" : "hint warn" }, ss.channel ? `To ${ss.channel}. Nothing goes up until you press the button below.`
          : "No channel is connected: Settings → YouTube."),
        ss.blocked_until ? el("span", { class: "hint warn" }, `YouTube's daily limit is used up: they start going up after ${ss.blocked_until}.`) : null,
        ss.landscape ? el("span", { class: "hint warn" }, "These Shorts are landscape, so YouTube would take them as ordinary videos. Make them again first: they come out in portrait.") : null,
        el("div", { class: "pk-cols" },
          el("div", { class: "pk-col" },
            card(`Shorts: ${picked.length} of ${ss.items.length} ticked`, null,
              el("div", { class: "pk-line" },
                el("button", { type: "button", class: "ghost small", onclick: () => all(ss.items.filter((it) => it.state !== "posted").map((it) => it.file)) }, "All not posted"),
                el("button", { type: "button", class: "ghost small", onclick: () => all([]) }, "None")),
              ss.items.length ? list : el("span", { class: "pk-empty" }, "No Shorts to upload yet."))),
          el("div", { class: "pk-col" },
            card("Title and description", null,
              el("label", { class: "pk-field" }, "Title (each gets its part number)", title),
              el("label", { class: "pk-field" }, "Tags", tags),
              el("span", { class: "hint" }, "Tags go in the description as hashtags, and in what YouTube searches by."),
              picked[0] ? el("details", {}, el("summary", {}, "The description"), el("pre", { class: "yt-pv-desc" }, picked[0].description)) : null,
              el("span", { class: "hint" }, ss.video_up
                ? "The description links to the full recap and asks viewers to subscribe. Its text is set in Settings → YouTube."
                : "Post the full video first and the descriptions link to it, so viewers go on to the whole recap. The text is set in Settings → YouTube.")),
            card("Who sees them", null,
              pills("yt-privacy-s", PRIVACY, sc.shorts_privacy, (v) => { sc.shorts_privacy = v; drawShorts(); }),
              about(PRIVACY, sc.shorts_privacy), el("span", { class: "hint" }, AUDIT)),
            card("When", null,
              pills("yt-when-s", SHORTS, sc.shorts, (v) => { sc.shorts = v; drawShorts(); }), about(SHORTS, sc.shorts),
              sc.shorts === "daily" ? el("label", { class: "pk-line" }, "At", time) : null,
              ss.video_at ? el("span", { class: "hint" }, `The full video is scheduled: it goes public ${ss.video_at}, and the Shorts go up after it.`) : null,
              sc.shorts === "all" && days > 1 ? el("span", { class: "hint" }, `YouTube takes about 6 uploads a day this way, so ${picked.length} take about ${days} days. The rest carry on by themselves each day while Recap Studio is open.`) : null),
            sc.playlist ? card("Also", null, el("label", { class: "check" }, el("input", { type: "checkbox", checked: !!sc.playlist_shorts,
              onchange: (e) => { sc.playlist_shorts = e.target.checked; } }), " Add them to the video's playlist")) : null))].filter(Boolean)));
      sacts.replaceChildren(...[
        el("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Close"),
        ss.waiting ? el("button", { type: "button", class: "ghost", onclick: async () => {
          try { ss = await api(`${at()}/shorts/stop`, { method: "POST" }); drawShorts(); } catch (e) { R.notify(e.message); }
        } }, `Stop the ${ss.waiting} waiting`) : null,
        el("span", { class: "grow" }),
        el("button", { type: "button", class: "primary", disabled: !ss.channel || !picked.length, onclick: async (e) => {
          e.currentTarget.disabled = true;
          try {
            await keep();
            await api(`${at()}/shorts/post`, { method: "POST", json: { files: [...on], mode: sc.shorts } });
          } catch (err) { drawShorts(); return R.notify(err.message, "Not uploaded"); }
          sd.close();
          R.reload();
        } }, `${sc.shorts === "daily" ? "Schedule" : "Upload"} ${picked.length} ${picked.length === 1 ? "Short" : "Shorts"} (${who})`)].filter(Boolean));
    }
  }
})();
