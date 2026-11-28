// Site probe for learning a new store adapter (storeapi.py probe). Records the site's own network calls in the
// store's window and summarises them, so an agent can see which JSON endpoints search and change the cart without
// reading whole pages. Values that look personal are redacted; nothing leaves the user's machine.
({
  name: "_probe",

  async start(page) {
    if (!page.__bcProbe) {
      page.__bcProbe = { log: [], pending: [] };
      page.__bcProbeHandler = (resp) => {
        const P = page.__bcProbe;
        if (!P || P.log.length >= 300) return;
        const req = resp.request();
        const type = req.resourceType();
        if (!["fetch", "xhr", "document"].includes(type)) return;
        const url = resp.url();
        if (/\.(png|jpe?g|gif|svg|webp|woff2?|css|js)(\?|$)/i.test(url)) return;
        if (/google|facebook|doubleclick|hotjar|clarity|analytics|gtm|sentry|tiktok|criteo|taboola|yotpo|datadog|newrelic|nr-data|cdn-cgi|browser-intake|segment|mixpanel|amplitude|glassix|intercom|zendesk|onesignal|cookiebot|cookieyes|recaptcha|bing|linkedin|pinterest|snapchat|adservice|outbrain/i.test(url)) return;
        const rec = { t: Date.now(), type, method: req.method(), url, status: resp.status(),
                      ctype: (resp.headers()["content-type"] || "").split(";")[0],
                      post: (req.postData() || "").slice(0, 600) || null,
                      req_headers: Object.keys(req.headers()).filter(h => /auth|token|session|csrf|x-/i.test(h)) };
        P.log.push(rec);
        P.pending.push(resp.text().then(txt => { rec.size = txt.length; rec.body = txt.slice(0, 400000); })
                         .catch(() => {}));
      };
      page.on("response", page.__bcProbeHandler);
    } else {
      page.__bcProbe.log = []; page.__bcProbe.pending = [];
    }
    return { recording: true, url: page.url() };
  },

  async stop(page) {
    if (page.__bcProbeHandler) page.off("response", page.__bcProbeHandler);
    page.__bcProbe = null; page.__bcProbeHandler = null;
    return { recording: false };
  },

  // Type the query in the site's own search box (best guess), press Enter, wait, then summarise.
  async search(page, q) {
    await this.start(page);
    // the visible text box that looks most like the site's search (any language: type, name, id, class, labels)
    const found = await page.evaluate(() => {
      const WORD = /search|query|find|suche|buscar|recherche|cerca|zoek|szuk|חיפוש|חפש|بحث|поиск|検索|搜索/i;
      let best = null, bestScore = 0;
      for (const i of document.querySelectorAll('input, textarea')) {
        if (!(i.offsetWidth || i.offsetHeight) || !["search", "text", ""].includes(i.type) && i.tagName === "INPUT") continue;
        const txt = [i.name, i.id, i.className, i.placeholder, i.getAttribute("aria-label"), i.getAttribute("role")].join(" ");
        const sc = (i.type === "search" ? 3 : 0) + (WORD.test(txt) ? 3 : 0) + (i.name === "q" ? 2 : 0) +
                   (i.closest("header, nav, [role=search], form[role=search]") ? 1 : 0);
        if (sc > bestScore) { best = i; bestScore = sc; }
      }
      if (!best || bestScore < 3) return null;
      document.querySelectorAll("[data-bc-probe]").forEach(e => e.removeAttribute("data-bc-probe"));
      best.setAttribute("data-bc-probe", "1");
      return best.placeholder || best.getAttribute("aria-label") || best.name || best.id || "search box";
    });
    let used = null;
    if (found) {
      const el = page.locator("[data-bc-probe]").first();
      try {
        await el.click({ timeout: 4000 }).catch(() => el.focus());
        await el.fill(q, { timeout: 4000 });
        await page.waitForTimeout(800);
        await el.press("Enter");
        used = found;
      } catch (e) { used = null; }
    }
    const settle = async () => {
      await page.waitForTimeout(2500);
      try { await page.waitForLoadState("networkidle", { timeout: 8000 }); } catch (e) {}
    };
    await settle();
    let out = await this.dump(page, { query: q });
    if (used && !out.calls.some(c => c.has_query) && !decodeURIComponent(page.url()).includes(q)) {
      // Enter did nothing (a type-ahead box): submit its form, or click the button next to it
      try {
        const el = page.locator("[data-bc-probe]").first();
        const how = await el.evaluate(e => {
          // only a submit button of the box's own form, or a button that says "search" (never another button:
          // it could be "add to cart")
          const WORD = /search|find|suche|buscar|recherche|cerca|zoek|חיפוש|חפש|بحث|поиск|検索|搜索/i;
          const f = e.closest("form");
          const near = e.closest("form, [role=search], header, nav") || e.parentElement.parentElement;
          const b = (f && f.querySelector("button[type=submit], input[type=submit]")) ||
                    [...near.querySelectorAll("button, [role=button]")].find(x =>
                      WORD.test([x.getAttribute("aria-label"), x.title, x.className, x.id, x.textContent].join(" ")) &&
                      !/cart|basket|add|הוסף|סל|עגלה/i.test([x.getAttribute("aria-label"), x.className, x.textContent].join(" ")));
          if (b) { b.click(); return "search button"; }
          if (f) { f.requestSubmit ? f.requestSubmit() : f.submit(); return "form"; }
          return null;
        });
        if (how) { await settle(); out = await this.dump(page, { query: q }); used += " (+" + how + ")"; }
      } catch (e) {}
    }
    if (!out.calls.some(c => c.has_query) && !decodeURIComponent(page.url()).includes(q)) {
      // still nothing: try the usual search page addresses (read only)
      const base = new URL(page.url()).origin + (new URL(page.url()).pathname.match(/^\/(?:online\/)?[a-z]{2}(?:-[a-z]{2})?\//i) || ["/"])[0];
      const tries = ["search?q=", "search?text=", "search?query=", "search/", "?s="].map(x => base + x + encodeURIComponent(q));
      for (const u of tries) {
        try {
          const r = await page.goto(u, { waitUntil: "domcontentloaded", timeout: 15000 });
          await settle();
          const body = r ? await page.content() : "";
          if (r && r.status() < 400 && body.split(q).length > 3) { used = (used || "") + " (search page " + u + ")"; break; }
        } catch (e) {}
      }
      out = await this.dump(page, { query: q });
    }
    out.search_box = used || "not found: open the search yourself (basket-browser <chain> snapshot / click / type) " +
                             "while recording, then run probe dump";
    return out;
  },

  async dump(page, opts) {
    opts = opts || {};
    const P = page.__bcProbe;
    if (!P) return { error: "not recording: run probe start first" };
    await Promise.all(P.pending);
    const q = (opts.query || "").trim().toLowerCase();
    const SECRET = /pass|token|secret|auth|cookie|session|card|cvv|iban|account_?n|ssn|birth/i;
    const PERSON = /^(first|last|full|user|customer|contact)_?name$|email|phone|mobile|tel$|address|street|city|zip|postal|id_?number|teudat/i;
    const redact = (k, v) => {
      if (typeof v !== "string" && typeof v !== "number") return v;
      if (SECRET.test(k) || PERSON.test(k)) return "<redacted>";
      const s = String(v);
      if (/@[\w-]+\.\w/.test(s) || /^\+?\d[\d -]{8,}$/.test(s) && !/^\d{8,14}$/.test(s)) return "<redacted>";
      return s.length > 60 ? s.slice(0, 60) + "…" : v;
    };
    const sample = (o) => {
      const r = {};
      for (const [k, v] of Object.entries(o).slice(0, 40)) {
        if (v && typeof v === "object") r[k] = Array.isArray(v) ? `[${v.length}]` : `{${Object.keys(v).slice(0, 8).join(",")}}`;
        else r[k] = redact(k, v);
      }
      return r;
    };
    const arrays = (node, path, out, depth) => {     // arrays of objects inside a JSON answer (products, cart lines)
      if (!node || typeof node !== "object" || depth > 6 || out.length >= 4) return;
      if (Array.isArray(node)) {
        const objs = node.filter(x => x && typeof x === "object" && !Array.isArray(x));
        if (objs.length) { out.push({ path: path || "$", length: node.length, first: sample(objs[0]) }); return; }
        return;
      }
      for (const [k, v] of Object.entries(node)) arrays(v, path ? path + "." + k : k, out, depth + 1);
    };
    const calls = [];
    for (const r of P.log) {
      const c = { type: r.type, method: r.method, status: r.status, url: r.url.length > 300 ? r.url.slice(0, 300) + "…" : r.url,
                  ctype: r.ctype, size: r.size || 0 };
      if (r.post) c.post = r.post.replace(/("?(?:pass\w*|token|email|phone)"?\s*[:=]\s*)("[^"]*"|[^&,}]*)/gi, "$1<redacted>");
      if (r.req_headers.length) c.headers = r.req_headers;
      const body = r.body || "";
      if (q) c.has_query = body.toLowerCase().includes(q) || decodeURIComponent(r.url).toLowerCase().includes(q);
      if (/json/.test(r.ctype) || /^\s*[\[{]/.test(body)) {
        try {
          const j = JSON.parse(body);
          c.top = Array.isArray(j) ? `[${j.length}]` : Object.keys(j).slice(0, 20);
          const a = []; arrays(j, "", a, 0); if (a.length) c.arrays = a;
        } catch (e) { c.note = "not valid JSON (cut or other format)"; }
      } else if (r.type === "document" && body) {
        const m = body.match(/<script[^>]*(id="__NEXT_DATA__"|__NUXT__|window\.__\w+__\s*=)/);
        if (m) c.embedded_state = m[1];
        c.product_tags = (body.match(/data-(product|sku|item)[\w-]*=/gi) || []).slice(0, 5);
      }
      calls.push(c);
    }
    // the interesting ones first: JSON with arrays, answers containing the query, writes (POST/PUT/PATCH/DELETE)
    const score = c => (c.arrays ? 4 : 0) + (c.has_query ? 5 : 0) + (c.method !== "GET" ? 2 : 0) + (c.status >= 400 ? -3 : 0);
    calls.sort((a, b) => score(b) - score(a));
    const globals = await page.evaluate(() => {
      const f = document.createElement("iframe"); f.style.display = "none"; document.body.appendChild(f);
      const std = new Set(Object.getOwnPropertyNames(f.contentWindow)); f.remove();
      const own = Object.getOwnPropertyNames(window).filter(k => !std.has(k) && !/^on|^webkit|^__zone|^_gr|^ga|^fb|^dataLayer|^google|^hj|^clarity/i.test(k));
      const fw = [];
      if (window.__NEXT_DATA__) fw.push("next.js (__NEXT_DATA__)");
      if (window.__NUXT__ || window.$nuxt) fw.push("nuxt (window.$nuxt.$store = Vuex)");
      if (window.angular) fw.push("angularjs (angular.element(document.body).injector())");
      if (document.querySelector("[ng-version]")) fw.push("angular");
      if (window.Shopify) fw.push("shopify (/search/suggest.json, /cart.js, /cart/add.js)");
      if (window.wc || window.woocommerce_params || window.wc_add_to_cart_params) fw.push("woocommerce (/wp-json/wc/store/v1/)");
      if (window.Magento || window.require && window.require.s && window.require.s.contexts) fw.push("magento?");
      if (window.ACC) fw.push("sap hybris (ACC)");
      if (window.__VUE__ || document.querySelector("[data-v-app]")) fw.push("vue 3");
      if (document.querySelector("#__next, [data-reactroot]")) fw.push("react");
      return { frameworks: fw, globals: own.slice(0, 60), storage_keys: Object.keys(localStorage).slice(0, 40),
               url: location.href, title: document.title.slice(0, 80) };
    });
    return { page: globals, calls: calls.slice(0, opts.max || 25), recorded: P.log.length };
  },
})
