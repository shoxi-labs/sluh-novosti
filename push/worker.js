// Sluh novosti - Cloudflare Worker za obavijesti (Web Push).
//
// Pamti samo adrese za dostavu obavijesti koje daje preglednik (bez imena, e-maila ili drugih podataka),
// zadnju poruku za obavijest i svoje VAPID ključeve (stvori ih sam pri prvom pozivu; nitko ih ne kopira).
//
// Postavke u Cloudflareu (Worker → Settings → Bindings / Variables and Secrets):
//   KV namespace binding:  SUBS            (spremište)
//   Variable:              ALLOWED_ORIGIN = https://shoxi-labs.github.io
//   Secret:                ADMIN_TOKEN     (lozinka po izboru; ista kao GitHub secret PUSH_ADMIN_TOKEN)
//   Secret:                GH_TOKEN        (GitHub ključ samo za pokretanje Actions; za osvježavanje svaki sat)
//   Trigger Events → Cron: 23 * * * *      (svaki sat)
//
// Javno:      GET /key   POST /subscribe {endpoint}   POST /unsubscribe {endpoint}   GET /latest
// S lozinkom: POST /notify {title, body, url, offset}  - šalje do 45 obavijesti po pozivu, vraća next_offset
//
// Zasebni popis: ?list=soniox uz bilo koji poziv (stranica „Novo u Sonioxu”). Popisi se ne miješaju:
// tko prati jedno, ne dobiva obavijesti drugoga. Bez ?list sve radi kao i prije (Sluh novosti).

const SITE = "https://shoxi-labs.github.io/sluh-novosti/";
const LISTS = {
  "": { prefix: "s:", latest: "latest", ttl: 86400, fallback: { title: "Sluh novosti", body: "Stigle su nove vijesti.", url: SITE } },
  soniox: {
    prefix: "l:soniox:", latest: "latest:soniox", ttl: 28 * 86400, // novosti su rijetke, pa obavijest čeka do 4 tjedna
    fallback: {
      title: "Novo u Sonioxu", body: "Izašla je nova objava.", url: "https://shoxi-labs.github.io/soniox-novosti/",
      en: { title: "New in Soniox", body: "There is a new update.", url: "https://shoxi-labs.github.io/en/soniox-news/" },
    },
  },
};
const BATCH = 45; // besplatni Workers: najviše 50 vanjskih poziva po zahtjevu

const PUSH_HOSTS = [
  /(^|\.)fcm\.googleapis\.com$/,          // Chrome, Edge, Android, Samsung Internet
  /(^|\.)push\.services\.mozilla\.com$/,  // Firefox
  /(^|\.)push\.apple\.com$/,              // Safari, iPhone
  /(^|\.)notify\.windows\.com$/,          // stariji Edge
];

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const cors = {
      "Access-Control-Allow-Origin": env.ALLOWED_ORIGIN || "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Authorization",
      "Access-Control-Max-Age": "86400",
    };
    const json = (data, status = 200) =>
      new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json", ...cors } });

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });

    const listName = url.searchParams.get("list") || "";
    if (!Object.hasOwn(LISTS, listName)) return json({ error: "nepoznat popis" }, 400);
    const list = LISTS[listName];

    try {
      if (url.pathname === "/key" && request.method === "GET") {
        return json({ key: (await vapidKeys(env)).publicKey, list: listName });
      }

      if (url.pathname === "/latest" && request.method === "GET") {
        return json((await env.SUBS.get(list.latest, "json")) || list.fallback);
      }

      if (url.pathname === "/subscribe" && request.method === "POST") {
        const endpoint = validEndpoint(await readEndpoint(request));
        if (!endpoint) return json({ error: "neispravna adresa" }, 400);
        await env.SUBS.put(list.prefix + (await hash(endpoint)), "", { metadata: { e: endpoint } });
        return json({ ok: true });
      }

      if (url.pathname === "/unsubscribe" && request.method === "POST") {
        const endpoint = await readEndpoint(request);
        if (endpoint) await env.SUBS.delete(list.prefix + (await hash(endpoint)));
        return json({ ok: true });
      }

      if (url.pathname === "/notify" && request.method === "POST") {
        if (!authorized(request, env)) return json({ error: "nije dopušteno" }, 401);
        const msg = await request.json();
        const offset = Math.max(0, Number(msg.offset) || 0);
        if (offset === 0) {
          const latest = clean(msg, list.fallback);
          if (msg.en && list.fallback.en) latest.en = clean(msg.en, list.fallback.en);
          await env.SUBS.put(list.latest, JSON.stringify(latest));
        }
        const all = await listEndpoints(env, list.prefix);
        const batch = all.slice(offset, offset + BATCH);
        const keys = await vapidKeys(env);
        let sent = 0, removed = 0;
        const jwtCache = {};
        for (const ep of batch) {
          const aud = new URL(ep).origin;
          jwtCache[aud] = jwtCache[aud] || (await vapidJwt(keys, aud));
          const r = await fetch(ep, {
            method: "POST",
            headers: { Authorization: `vapid t=${jwtCache[aud]}, k=${keys.publicKey}`, TTL: String(list.ttl), Urgency: "normal" },
            body: "",
          });
          if (r.ok) sent++;
          else if (r.status === 404 || r.status === 410) { // obavijesti isključene ili preglednik obrisan
            await env.SUBS.delete(list.prefix + (await hash(ep)));
            removed++;
          }
        }
        const next = offset + BATCH < all.length ? offset + BATCH - removed : null;
        return json({ total: all.length, sent, removed, next_offset: next });
      }

      return json({ error: "nema" }, 404);
    } catch (err) {
      return json({ error: "greška" }, 500);
    }
  },

  // Svaki sat (Settings → Trigger Events → Cron) pokreni osvježavanje vijesti na GitHubu - GitHubovo
  // vlastito zakazivanje zna kasniti i satima. Treba secret GH_TOKEN (smije samo pokretati Actions).
  async scheduled(event, env, ctx) {
    if (!env.GH_TOKEN) return;
    const res = await fetch("https://api.github.com/repos/shoxi-labs/sluh-novosti/actions/workflows/update.yml/dispatches", {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GH_TOKEN}`,
        accept: "application/vnd.github+json",
        "user-agent": "sluh-novosti-worker",
        "content-type": "application/json",
      },
      body: JSON.stringify({ ref: "main" }),
    });
    if (!res.ok) console.log("GitHub", res.status, await res.text());
  },
};

function clean(msg, fallback) {
  return {
    title: String(msg.title || fallback.title).slice(0, 120),
    body: String(msg.body || "").slice(0, 300),
    url: String(msg.url || fallback.url).slice(0, 500),
  };
}

async function listEndpoints(env, prefix) {
  const out = [];
  let cursor;
  do {
    const page = await env.SUBS.list({ prefix, cursor });
    for (const k of page.keys) if (k.metadata && k.metadata.e) out.push(k.metadata.e);
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

// --- VAPID (ES256), ključevi se stvore jednom i čuvaju u KV ---
async function vapidKeys(env) {
  let stored = await env.SUBS.get("vapid", "json");
  if (!stored) {
    const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
    const priv = await crypto.subtle.exportKey("jwk", pair.privateKey);
    const pub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
    stored = { jwk: priv, publicKey: b64u(pub) };
    await env.SUBS.put("vapid", JSON.stringify(stored));
  }
  const key = await crypto.subtle.importKey("jwk", stored.jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  return { key, publicKey: stored.publicKey };
}

async function vapidJwt(keys, aud) {
  const enc = (o) => b64u(new TextEncoder().encode(JSON.stringify(o)));
  const unsigned = `${enc({ typ: "JWT", alg: "ES256" })}.${enc({ aud, exp: Math.floor(Date.now() / 1000) + 12 * 3600, sub: SITE })}`;
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, keys.key, new TextEncoder().encode(unsigned));
  return `${unsigned}.${b64u(new Uint8Array(sig))}`;
}

function b64u(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function readEndpoint(request) {
  try {
    const data = await request.json();
    return typeof data.endpoint === "string" ? data.endpoint : "";
  } catch {
    return "";
  }
}

function validEndpoint(endpoint) {
  if (!endpoint || endpoint.length > 1000) return "";
  try {
    const u = new URL(endpoint);
    if (u.protocol !== "https:") return "";
    return PUSH_HOSTS.some((re) => re.test(u.hostname)) ? endpoint : "";
  } catch {
    return "";
  }
}

function authorized(request, env) {
  const got = request.headers.get("Authorization") || "";
  const want = "Bearer " + (env.ADMIN_TOKEN || "");
  if (!env.ADMIN_TOKEN || got.length !== want.length) return false;
  let diff = 0;
  for (let i = 0; i < got.length; i++) diff |= got.charCodeAt(i) ^ want.charCodeAt(i);
  return diff === 0;
}

async function hash(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 40);
}
