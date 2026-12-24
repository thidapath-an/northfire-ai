/* NorthFire-AI · shared sign-in (Supabase Auth)
   NFAuth.init({roles}) → {sb, profile}  · NFAuth.api(url, opts) adds the access token
   Works offline in the field app with the last known profile. */
(function () {
  const T = {
    th: { title: "เข้าสู่ระบบ NorthFire-AI", in: "เข้าสู่ระบบ", up: "สมัครสมาชิก", email: "อีเมล", pw: "รหัสผ่าน (อย่างน้อย 8 ตัว)",
      name: "ชื่อ-นามสกุล", agency: "หน่วยงาน", agencyPh: "เช่น สถานีควบคุมไฟป่าพะเยา",
      consent: 'ข้าพเจ้ายินยอมให้เก็บและใช้ข้อมูลส่วนบุคคลตาม <a href="/privacy.html" target="_blank">ประกาศความเป็นส่วนตัว</a>',
      forgot: "ลืมรหัสผ่าน", google: "เข้าสู่ระบบด้วย Google", or: "หรือ", checkMail: "ส่งอีเมลยืนยันแล้ว กรุณาเปิดลิงก์ในอีเมลแล้วกลับมาเข้าสู่ระบบ",
      resetSent: "ส่งลิงก์ตั้งรหัสผ่านใหม่ไปที่อีเมลแล้ว", newPw: "ตั้งรหัสผ่านใหม่", save: "บันทึก",
      pendT: "รอผู้ดูแลอนุมัติบัญชี", pendD: "บัญชีของคุณสร้างแล้ว ผู้ดูแลระบบจะตรวจสอบและอนุมัติ จากนั้นจะใช้งานได้ทันที",
      again: "ตรวจสอบอีกครั้ง", out: "ออกจากระบบ", roleT: "บัญชีนี้ไม่มีสิทธิ์ใช้หน้านี้",
      roleD: "บัญชีเจ้าหน้าที่ภาคสนามใช้ได้ที่แอปภาคสนาม หากต้องการรันการวิเคราะห์ ให้ผู้ดูแลเปลี่ยนบทบาทเป็นนักวิจัย", toField: "ไปที่แอปภาคสนาม",
      needConsent: "กรุณายินยอมประกาศความเป็นส่วนตัว", needName: "กรุณากรอกชื่อ",
      roles: { officer: "เจ้าหน้าที่ภาคสนาม", researcher: "นักวิจัย", admin: "ผู้ดูแลระบบ" },
      roleAsk: "สมัครเพื่อใช้งานเป็น",
      rqOff: "📱 เจ้าหน้าที่ภาคสนาม", rqOffD: "บันทึกจุดไฟ/รูปถ่ายด้วยแอปภาคสนาม · <b>ใช้ได้ทันที</b>",
      rqRes: "🔬 นักวิจัย", rqResD: "รันการวิเคราะห์ แปลภาพ และดาวน์โหลดผล · <b>รอผู้ดูแลอนุมัติ</b> (ระหว่างรอใช้แอปภาคสนามได้)",
      rqWaitT: "คำขอเป็นนักวิจัยรอการอนุมัติ", rqWaitD: "ผู้ดูแลระบบได้รับแจ้งแล้ว ระหว่างนี้ใช้แอปภาคสนามได้ตามปกติ" },
    en: { title: "Sign in to NorthFire-AI", in: "Sign in", up: "Create account", email: "E-mail", pw: "Password (8+ characters)",
      name: "Full name", agency: "Agency", agencyPh: "e.g. Phayao Forest Fire Control Station",
      consent: 'I consent to the collection and use of my personal data under the <a href="/privacy.html" target="_blank">privacy notice</a>',
      forgot: "Forgot password", google: "Continue with Google", or: "or", checkMail: "Confirmation e-mail sent. Open the link, then sign in",
      resetSent: "Password reset link sent", newPw: "Set a new password", save: "Save",
      pendT: "Waiting for approval", pendD: "Your account exists. An administrator will review and approve it",
      again: "Check again", out: "Sign out", roleT: "This account cannot use this page",
      roleD: "Field officer accounts use the field app. Ask an admin for the researcher role to run analyses", toField: "Open the field app",
      needConsent: "Please accept the privacy notice", needName: "Please enter your name",
      roles: { officer: "Officer", researcher: "Researcher", admin: "Admin" },
      roleAsk: "Sign up as",
      rqOff: "📱 Field officer", rqOffD: "Record fires and photos in the field app · <b>ready at once</b>",
      rqRes: "🔬 Researcher", rqResD: "Run analyses, label images and download results · <b>needs admin approval</b> (field app works meanwhile)",
      rqWaitT: "Researcher request waiting for approval", rqWaitD: "The administrators have been notified. Meanwhile you can use the field app" }
  };
  const lang = () => { try { return localStorage.getItem("nf_lang") || "th"; } catch (e) { return "th"; } };
  const t = k => T[lang()][k];
  let sb = null, cfg = null, profile = null;

  const css = `#nfa{position:fixed;inset:0;z-index:9000;background:radial-gradient(circle at 20% 10%,#4a2a17,#1d1613 60%);display:flex;align-items:center;justify-content:center;padding:16px;font-family:"IBM Plex Sans Thai",system-ui,sans-serif}
  #nfa{overflow:auto}#nfa .box{background:#fffdfa;border-radius:20px;max-width:420px;width:100%;padding:24px;margin:auto;box-shadow:0 30px 80px #0008;color:#201a16}
  #nfa .lg{width:44px;height:44px;border-radius:12px;background:radial-gradient(circle at 30% 30%,#fbbf24,#ea580c 55%,#9a3412);display:grid;place-items:center;color:#fff;font-weight:700;margin-bottom:10px}
  #nfa h2{margin:0 0 14px;font-size:19px}#nfa .tb{display:flex;background:#f1ebe3;border-radius:12px;padding:4px;margin-bottom:14px}
  #nfa .tb button{flex:1;border:0;background:none;padding:9px;border-radius:9px;font:inherit;font-weight:600;cursor:pointer;color:#6e635a}
  #nfa .tb button.on{background:#fff;color:#c2410c;box-shadow:0 1px 3px #0002}
  #nfa label{display:block;font-size:12.5px;color:#6e635a;margin:10px 0 5px}#nfa input[type=email],#nfa input[type=password],#nfa input[type=text]{width:100%;padding:11px 12px;border:1px solid #e6ded2;border-radius:11px;font:inherit;box-sizing:border-box}
  #nfa .cb{display:flex;gap:8px;align-items:flex-start;font-size:12.5px;margin-top:12px}#nfa .cb input{margin-top:3px}
  #nfa .go{width:100%;margin-top:16px;padding:13px;border:0;border-radius:12px;background:linear-gradient(120deg,#ea580c,#c2410c);color:#fff;font:inherit;font-weight:700;font-size:15px;cursor:pointer}
  #nfa .alt{width:100%;margin-top:8px;padding:11px;border:1px solid #e6ded2;border-radius:12px;background:#fff;font:inherit;font-weight:600;cursor:pointer}
  #nfa .msg{font-size:13px;margin-top:10px;padding:9px 12px;border-radius:10px;display:none}#nfa .msg.on{display:block}
  #nfa .msg.err{background:#fef2f2;color:#991b1b}#nfa .msg.ok{background:#ecfdf3;color:#14532d}
  #nfa .ln{font-size:12.5px;text-align:right;margin-top:8px}#nfa a{color:#c2410c}
  #nfa .or{text-align:center;color:#a39486;font-size:12px;margin:12px 0 0}
  #nfa .lang{position:absolute;top:16px;right:16px}#nfa .lang button{background:#ffffff22;color:#fff;border:0;border-radius:99px;padding:5px 12px;margin-left:4px;cursor:pointer;font:inherit;font-size:12.5px}
  .rq{display:grid;gap:8px;margin:4px 0 10px}.rqo{display:flex;gap:10px;align-items:flex-start;padding:9px 11px;border:1.5px solid #e7dccf;border-radius:10px;cursor:pointer;font-size:13px}
  .rqo:has(input:checked){border-color:#c2410c;background:#fff7ed}.rqo input{margin-top:3px}.rqo small{display:block;color:#78716c;font-size:11.5px;margin-top:2px;line-height:1.45}`;

  function shell(html) {
    let el = document.getElementById("nfa");
    if (!el) {
      const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
      el = document.createElement("div"); el.id = "nfa"; document.body.appendChild(el);
    }
    el.innerHTML = `<div class="lang"><button data-l="th">ไทย</button><button data-l="en">EN</button></div><div class="box"><div class="lg">NF</div>${html}</div>`;
    el.querySelectorAll(".lang button").forEach(b => b.onclick = () => { try { localStorage.setItem("nf_lang", b.dataset.l); } catch (e) {} el.dispatchEvent(new Event("relang")); });
    return el;
  }
  const close = () => { const e = document.getElementById("nfa"); if (e) e.remove(); };
  const ERR = {
    th: { "Invalid login credentials": "อีเมลหรือรหัสผ่านไม่ถูกต้อง", "Email not confirmed": "ยังไม่ได้ยืนยันอีเมล กรุณาเปิดลิงก์ในอีเมลที่ระบบส่งไป",
      "User already registered": "อีเมลนี้สมัครไว้แล้ว ใช้แท็บเข้าสู่ระบบ", "Password should be at least": "รหัสผ่านต้องยาวอย่างน้อย 8 ตัวอักษร",
      "Unable to validate email address": "รูปแบบอีเมลไม่ถูกต้อง", "rate limit": "ส่งคำขอบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่",
      "Failed to fetch": "เชื่อมต่อ Supabase ไม่ได้ ตรวจอินเทอร์เน็ต หรือค่า SUPABASE_URL ของระบบ", "ISO-8859-1": "ค่าคีย์ Supabase ของระบบมีตัวอักษรที่ไม่ถูกต้อง (แจ้งผู้ดูแลระบบ)",
      "provider is not enabled": "ยังไม่ได้เปิดการเข้าสู่ระบบด้วย Google" },
    en: { "Failed to fetch": "Cannot reach Supabase: check the connection or the server's SUPABASE_URL", "ISO-8859-1": "The server's Supabase key contains invalid characters (tell the administrator)" } };
  const nice = e => { const m = (e && (e.message || e.msg)) || String(e); const d = ERR[lang()] || {};
    const w = m.match(/only request this after (\d+) second/);
    if (w) return lang() === "th" ? `กดซ้ำเร็วเกินไป ระบบกันการส่งซ้ำเพื่อความปลอดภัย รออีก ${w[1]} วินาที แล้วลองใหม่ (ถ้าสมัครไปแล้ว ให้ใช้แท็บเข้าสู่ระบบ)` : `Too many requests. Wait ${w[1]} seconds and try again (if you already signed up, use Sign in)`;
    for (const k in d) if (m.includes(k)) return d[k]; return m; };
  const msg = (el, k, m) => { const x = el.querySelector(".msg"); x.className = "msg on " + k; x.textContent = m; };

  function loginForm(mode = "in") {
    return new Promise(resolve => {
      const draw = () => {
        const el = shell(`<h2>${t("title")}</h2><div class="tb"><button data-m="in" class="${mode === "in" ? "on" : ""}">${t("in")}</button><button data-m="up" class="${mode === "up" ? "on" : ""}">${t("up")}</button></div>
          ${mode === "up" ? `<label>${t("name")}</label><input type="text" id="a_name" autocomplete="name"><label>${t("agency")}</label><input type="text" id="a_ag" placeholder="${t("agencyPh")}">
          <label>${t("roleAsk")}</label><div class="rq">${["officer","researcher"].map((r,i)=>`<label class="rqo"><input type="radio" name="a_rq" value="${r}" ${i===0?"checked":""}><span><b>${t(i?"rqRes":"rqOff")}</b><small>${t(i?"rqResD":"rqOffD")}</small></span></label>`).join("")}</div>` : ""}
          <label>${t("email")}</label><input type="email" id="a_em" autocomplete="email"><label>${t("pw")}</label><input type="password" id="a_pw" autocomplete="${mode === "up" ? "new-password" : "current-password"}">
          ${mode === "up" ? `<div class="cb"><input type="checkbox" id="a_cs"><span>${t("consent")}</span></div>` : `<div class="ln"><a href="#" id="a_fg">${t("forgot")}</a></div>`}
          <button class="go" id="a_go">${mode === "up" ? t("up") : t("in")}</button>
          ${cfg && cfg.google ? `<div class="or">${t("or")}</div><button class="alt" id="a_gg">G · ${t("google")}</button>` : ""}<div class="msg"></div>`);
        el.addEventListener("relang", draw, { once: true });
        el.querySelectorAll(".tb button").forEach(b => b.onclick = () => { mode = b.dataset.m; draw(); });
        const em = () => el.querySelector("#a_em").value.trim(), pw = () => el.querySelector("#a_pw").value;
        el.querySelectorAll("input").forEach(i => i.addEventListener("keydown", e => { if (e.key === "Enter") el.querySelector("#a_go").click(); }));
        const go = el.querySelector("#a_go");
        go.onclick = async () => {
          if (go.disabled) return;                      // no double submit (Supabase rate-limits repeats)
          go.disabled = true; const label = go.textContent; go.textContent = "…";
          try { await submit(); } finally { if (go.isConnected) { go.disabled = false; go.textContent = label; } }
        };
        const submit = async () => {
          if (mode === "up") {
            const name = el.querySelector("#a_name").value.trim();
            if (!name) return msg(el, "err", t("needName"));
            if (!el.querySelector("#a_cs").checked) return msg(el, "err", t("needConsent"));
            let data, error;
            try { ({ data, error } = await sb.auth.signUp({ email: em(), password: pw(), options: { emailRedirectTo: location.href,
              data: { full_name: name, agency: el.querySelector("#a_ag").value.trim(), requested_role: (el.querySelector('input[name=a_rq]:checked')||{}).value || "officer", consent_at: new Date().toISOString() } } })); } catch (e) { error = e; }
            if (error) return msg(el, "err", nice(error));
            if (data.session) resolve(data.session); else msg(el, "ok", t("checkMail"));
          } else {
            let data, error;
            try { ({ data, error } = await sb.auth.signInWithPassword({ email: em(), password: pw() })); } catch (e) { error = e; }
            if (error) return msg(el, "err", nice(error));
            resolve(data.session);
          }
        };
        const gg = el.querySelector("#a_gg");
        if (gg) gg.onclick = async () => { const { error } = await sb.auth.signInWithOAuth({ provider: "google", options: { redirectTo: location.href } }); if (error) msg(el, "err", nice(error)); };
        const fg = el.querySelector("#a_fg");
        if (fg) fg.onclick = async e => { e.preventDefault(); if (!em()) return msg(el, "err", t("email"));
          const { error } = await sb.auth.resetPasswordForEmail(em(), { redirectTo: location.origin + location.pathname });
          error ? msg(el, "err", nice(error)) : msg(el, "ok", t("resetSent")); };
      };
      draw();
    });
  }

  function newPassword() {
    return new Promise(resolve => {
      const el = shell(`<h2>${t("newPw")}</h2><label>${t("pw")}</label><input type="password" id="a_np"><button class="go" id="a_sv">${t("save")}</button><div class="msg"></div>`);
      el.querySelector("#a_sv").onclick = async () => {
        const { error } = await sb.auth.updateUser({ password: el.querySelector("#a_np").value });
        error ? msg(el, "err", error.message) : resolve();
      };
    });
  }

  function block(title, desc, extra = "") {
    return new Promise(resolve => {
      const el = shell(`<h2>${title}</h2><p style="color:#6e635a;font-size:14px">${desc}</p>${extra}
        <button class="go" id="a_again">${t("again")}</button><button class="alt" id="a_out">${t("out")}</button>`);
      el.querySelector("#a_again").onclick = () => resolve("again");
      el.querySelector("#a_out").onclick = async () => { await signOut(); resolve("out"); };
    });
  }

  async function loadProfile(uid) {
    try {
      const { data, error } = await sb.from("profiles").select("*").eq("id", uid).single();
      if (error) throw error;
      try { localStorage.setItem("nf_profile", JSON.stringify(data)); } catch (e) {}
      return data;
    } catch (e) {
      try { const c = JSON.parse(localStorage.getItem("nf_profile") || "null"); if (c && c.id === uid) return c; } catch (_) {}
      throw e;
    }
  }

  async function init(opts = {}) {
    cfg = await fetch("/api/config").then(r => r.json()).catch(() => ({ auth: true, offline: true, ...(JSON.parse(localStorage.getItem("nf_cfg") || "{}")) }));
    if (!cfg.offline) try { localStorage.setItem("nf_cfg", JSON.stringify(cfg)); } catch (e) {}
    if (cfg.problems && cfg.problems.length) {
      shell(`<h2>⚠️ ${lang() === "th" ? "ตั้งค่าระบบไม่ถูกต้อง" : "Server configuration error"}</h2><p style="color:#6e635a;font-size:13.5px">${lang() === "th" ? "ผู้ดูแลระบบต้องแก้ค่าต่อไปนี้ (ไฟล์ .env หรือ env ของ Cloud Run) แล้วเปิดระบบใหม่" : "The administrator must fix these settings (.env or Cloud Run env vars) and restart"}:</p><ul style="font-size:13px">${cfg.problems.map(p => `<li>${p}</li>`).join("")}</ul>`);
      return new Promise(() => {});
    }
    if (!cfg.auth) { profile = { id: "local", full_name: "local", role: "admin", approved: true, local: true }; return { sb: null, profile }; }
    sb = window.supabase.createClient(cfg.supabase_url, cfg.supabase_anon_key, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true } });
    let recovering = false, helloSent = false;
    sb.auth.onAuthStateChange((ev, ses) => {
      if (ev === "PASSWORD_RECOVERY") recovering = true;
      // another account signed in (e.g. in another tab): reload so no screen keeps the previous user's rights
      if (profile && !profile.local && ((ev === "SIGNED_OUT") || (ev === "SIGNED_IN" && ses && ses.user.id !== profile.id))) location.reload();
    });
    for (;;) {
      let { data: { session } } = await sb.auth.getSession();
      if (recovering) { await newPassword(); recovering = false; }
      if (!session) session = await loginForm();
      try { profile = await loadProfile(session.user.id); }
      catch (e) { if (!navigator.onLine) { close(); return { sb, profile: { id: session.user.id, full_name: "", role: "officer", approved: true } }; } await signOut(); continue; }
      if (!profile.approved && !helloSent) {        // new account: auto-approve (if enabled) and e-mail the admins
        helloSent = true;
        try { const r = await fetch("/api/signup-hello", { method: "POST", headers: { Authorization: "Bearer " + session.access_token } });
          if (r.ok && (await r.json()).approved) profile = await loadProfile(session.user.id); } catch (e) {}
      }
      if (!profile.approved) { await block(t("pendT"), t("pendD")); continue; }
      if (opts.roles && !opts.roles.includes(profile.role)) {
        const waiting = profile.requested_role === "researcher" && profile.role === "officer";
        const r = await block(waiting ? t("rqWaitT") : t("roleT"), waiting ? t("rqWaitD") : t("roleD"), `<a class="alt" style="display:block;text-align:center;text-decoration:none;box-sizing:border-box" href="/field">${t("toField")}</a>`);
        continue;
      }
      close();
      return { sb, profile };
    }
  }

  async function token() {
    if (!sb) return "";
    const { data: { session } } = await sb.auth.getSession();
    return session ? session.access_token : "";
  }
  async function api(url, opts = {}) {
    const tk = await token();
    opts.headers = Object.assign({}, opts.headers || {}, tk ? { Authorization: "Bearer " + tk } : {});
    const r = await fetch(url, opts);
    if (r.status === 401 && sb) { await sb.auth.refreshSession(); const tk2 = await token(); opts.headers.Authorization = "Bearer " + tk2; return fetch(url, opts); }
    return r;
  }
  async function signOut() { if (sb) await sb.auth.signOut(); try { localStorage.removeItem("nf_profile"); } catch (e) {} }
  function chip(el, onOut) {
    if (!profile || profile.local) return;
    el.innerHTML = `<span style="font-size:12.5px;opacity:.9">${profile.full_name || profile.email} · ${T[lang()].roles[profile.role]}</span>
      <button style="margin-left:8px;border:0;background:#ffffff1f;color:#fff;border-radius:8px;padding:5px 10px;cursor:pointer;font:inherit;font-size:12.5px">${t("out")}</button>`;
    el.querySelector("button").onclick = async () => { await signOut(); (onOut || (() => location.reload()))(); };
  }
  window.NFAuth = { init, api, token, signOut, chip, get sb() { return sb; }, get profile() { return profile; }, roleName: r => T[lang()].roles[r] };
})();
