/**
 * OBHOD Office Subscription Worker (Cloudflare Workers + KV)
 *
 * Public endpoints:
 *   GET /sub/<token>  -> OBHOD Bundle v1 JSON (per-user + optional shared profiles)
 *   GET /health       -> { ok: true }
 *
 * Admin UI & API (Authorization: Bearer <ADMIN_TOKEN>):
 *   GET    /admin
 *   GET    /admin/shared
 *   PUT    /admin/shared
 *   GET    /admin/users
 *   POST   /admin/users
 *   GET    /admin/users/<token>
 *   GET    /admin/users/<token>/preview
 *   PUT    /admin/users/<token>
 *   DELETE /admin/users/<token>
 */

import { ADMIN_HTML } from "./admin_ui.js";

const SHARED_KEY = "shared:config";
const USER_PREFIX = "user:";
const SEEN_PREFIX = "seen:";
const MAX_ADMIN_BODY_BYTES = 512 * 1024;

const ADMIN_HTML_HEADERS = {
  "content-type": "text/html; charset=utf-8",
  "cache-control": "no-store",
  "x-frame-options": "DENY",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "content-security-policy":
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'",
};

function jsonResponse(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data, null, 2), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer",
      ...extraHeaders,
    },
  });
}

function base64Utf8(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

function timingSafeEqual(a, b) {
  const enc = new TextEncoder();
  const ba = enc.encode(String(a || ""));
  const bb = enc.encode(String(b || ""));
  if (ba.length !== bb.length || ba.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < ba.length; i++) diff |= ba[i] ^ bb[i];
  return diff === 0;
}

function isAdmin(request, env) {
  if (!env.ADMIN_TOKEN) return false;
  const auth = request.headers.get("authorization") || "";
  const match = auth.match(/^Bearer\s+(.+)$/i);
  if (!match) return false;
  return timingSafeEqual(match[1].trim(), env.ADMIN_TOKEN);
}

function generateToken() {
  const bytes = new Uint8Array(18);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function validTokenFormat(token) {
  return typeof token === "string" && /^[a-zA-Z0-9_-]{8,96}$/.test(token);
}

async function readJsonBody(request) {
  const text = await request.text();
  if (new TextEncoder().encode(text).length > MAX_ADMIN_BODY_BYTES) {
    return { error: "Payload too large", status: 413 };
  }
  try {
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { error: "Invalid JSON object", status: 400 };
    }
    return { data: parsed };
  } catch {
    return { error: "Invalid JSON body", status: 400 };
  }
}

function pickAllowed(obj, allowedKeys) {
  const out = {};
  for (const k of allowedKeys) {
    if (Object.prototype.hasOwnProperty.call(obj, k)) out[k] = obj[k];
  }
  return out;
}

async function getShared(env) {
  const raw = await env.SUBS_KV.get(SHARED_KEY, { type: "json" });
  if (raw && typeof raw === "object") return raw;
  return {
    title: "Офисный VPN",
    update_interval: 1,
    update_interval_minutes: 30,
    fallback_urls: [],
    defaults: { vpn_mode: "all", auto_select: true },
    profiles: [],
  };
}

function mergeProfiles(userProfiles, sharedProfiles, excludeIds) {
  const excluded = new Set(Array.isArray(excludeIds) ? excludeIds.map(String) : []);
  const byId = new Map();
  const unnamed = [];

  const add = (list) => {
    if (!Array.isArray(list)) return;
    for (const item of list) {
      if (!item || (typeof item === "object" && item.enabled === false)) continue;
      if (typeof item === "object" && item.id) {
        const id = String(item.id);
        if (!byId.has(id)) byId.set(id, item);
      } else {
        unnamed.push(item);
      }
    }
  };

  add(userProfiles);
  if (Array.isArray(sharedProfiles)) {
    const filtered = sharedProfiles.filter((p) => !(p && typeof p === "object" && p.id && excluded.has(String(p.id))));
    add(filtered);
  }

  const combined = [...byId.values(), ...unnamed];
  combined.sort((a, b) => {
    const pa = (a && typeof a === "object" && Number.isFinite(Number(a.priority))) ? Number(a.priority) : 100;
    const pb = (b && typeof b === "object" && Number.isFinite(Number(b.priority))) ? Number(b.priority) : 100;
    return pa - pb;
  });
  return combined;
}

function buildUserBundle(user, shared) {
  const includeShared = user.include_shared !== false;
  const profiles = mergeProfiles(
    user.profiles || [],
    includeShared ? (shared.profiles || []) : [],
    user.exclude_shared_ids || [],
  );
  const title = (user.title || (user.name ? `Офисный VPN — ${user.name}` : shared.title || "Офисный VPN")).slice(0, 64);
  const updateInterval = Number(user.update_interval || shared.update_interval || 1);
  const updateIntervalMinutes = Number(user.update_interval_minutes || shared.update_interval_minutes || 30);
  const defaults = { ...(shared.defaults || {}), ...(user.defaults || {}) };
  const fallbackUrls = Array.isArray(user.fallback_urls) && user.fallback_urls.length
    ? user.fallback_urls
    : (Array.isArray(shared.fallback_urls) ? shared.fallback_urls : []);

  return {
    title,
    updateInterval,
    bundle: {
      obhod_bundle: 1,
      title,
      update_interval: updateInterval,
      update_interval_minutes: updateIntervalMinutes,
      ...(fallbackUrls.length ? { fallback_urls: fallbackUrls } : {}),
      ...(Object.keys(defaults).length ? { defaults } : {}),
      profiles,
    },
  };
}

async function handlePublicSub(request, env, ctx, token) {
  if (!validTokenFormat(token)) return jsonResponse({ error: "Not found" }, 404);
  const user = await env.SUBS_KV.get(USER_PREFIX + token, { type: "json" });
  if (!user || user.active === false) return jsonResponse({ error: "Not found" }, 404);

  const shared = await getShared(env);
  const { title, updateInterval, bundle } = buildUserBundle(user, shared);

  const seenRecord = {
    at: new Date().toISOString(),
    hwid: (request.headers.get("x-hwid") || "").slice(0, 64),
    os: (request.headers.get("x-device-os") || "").slice(0, 32),
    model: (request.headers.get("x-device-model") || "").slice(0, 64),
  };
  ctx.waitUntil(env.SUBS_KV.put(SEEN_PREFIX + token, JSON.stringify(seenRecord)));

  return jsonResponse(bundle, 200, {
    "profile-title": `base64:${base64Utf8(title)}`,
    "profile-update-interval": String(Math.max(1, Math.min(720, Math.round(updateInterval)))),
  });
}

const ALLOWED_SHARED_KEYS = [
  "title", "update_interval", "update_interval_minutes", "fallback_urls", "defaults", "profiles",
];
const ALLOWED_USER_KEYS = [
  "name", "note", "title", "active", "include_shared", "exclude_shared_ids",
  "profiles", "defaults", "update_interval", "update_interval_minutes", "fallback_urls",
];

async function handleAdmin(request, env, url) {
  if (!isAdmin(request, env)) return jsonResponse({ error: "Unauthorized" }, 401);
  const path = url.pathname;
  const method = request.method;

  if (path === "/admin/shared") {
    if (method === "GET") return jsonResponse(await getShared(env));
    if (method === "PUT") {
      const parsed = await readJsonBody(request);
      if (parsed.error) return jsonResponse({ error: parsed.error }, parsed.status);
      const prev = await getShared(env);
      const patch = pickAllowed(parsed.data, ALLOWED_SHARED_KEYS);
      const next = { ...prev, ...patch, updated_at: new Date().toISOString() };
      if (!Array.isArray(next.profiles)) next.profiles = [];
      await env.SUBS_KV.put(SHARED_KEY, JSON.stringify(next));
      return jsonResponse({ ok: true, shared: next });
    }
    return jsonResponse({ error: "Method not allowed" }, 405);
  }

  if (path === "/admin/users") {
    if (method === "GET") {
      const listed = await env.SUBS_KV.list({ prefix: USER_PREFIX });
      const users = await Promise.all(
        listed.keys.map(async (k) => {
          const token = k.name.slice(USER_PREFIX.length);
          const [u, seen] = await Promise.all([
            env.SUBS_KV.get(k.name, { type: "json" }),
            env.SUBS_KV.get(SEEN_PREFIX + token, { type: "json" }),
          ]);
          return {
            token,
            subscription_url: `${url.origin}/sub/${token}`,
            name: u?.name || "",
            note: u?.note || "",
            title: u?.title || "",
            active: u?.active !== false,
            include_shared: u?.include_shared !== false,
            personal_profiles: Array.isArray(u?.profiles) ? u.profiles.length : 0,
            last_seen: seen || null,
          };
        }),
      );
      return jsonResponse({ users });
    }
    if (method === "POST") {
      const parsed = await readJsonBody(request);
      if (parsed.error) return jsonResponse({ error: parsed.error }, parsed.status);
      const body = parsed.data;
      const token = body.token && validTokenFormat(body.token) ? body.token : generateToken();
      if (body.token) {
        const exists = await env.SUBS_KV.get(USER_PREFIX + token);
        if (exists !== null) {
          return jsonResponse({ error: "Token already exists" }, 409);
        }
      }
      const record = {
        name: String(body.name || "").trim().slice(0, 64),
        note: String(body.note || "").trim().slice(0, 120),
        title: String(body.title || "").trim().slice(0, 64),
        active: body.active !== false,
        include_shared: body.include_shared !== false,
        exclude_shared_ids: Array.isArray(body.exclude_shared_ids) ? body.exclude_shared_ids : [],
        profiles: Array.isArray(body.profiles) ? body.profiles : [],
        ...(body.defaults && typeof body.defaults === "object" ? { defaults: body.defaults } : {}),
        ...(body.update_interval ? { update_interval: Number(body.update_interval) } : {}),
        ...(body.update_interval_minutes ? { update_interval_minutes: Number(body.update_interval_minutes) } : {}),
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      await env.SUBS_KV.put(USER_PREFIX + token, JSON.stringify(record));
      return jsonResponse({ ok: true, token, subscription_url: `${url.origin}/sub/${token}`, user: record }, 201);
    }
    return jsonResponse({ error: "Method not allowed" }, 405);
  }

  const previewMatch = path.match(/^\/admin\/users\/([^/]+)\/preview$/);
  if (previewMatch && method === "GET") {
    const token = previewMatch[1];
    if (!validTokenFormat(token)) return jsonResponse({ error: "Invalid token" }, 400);
    const user = await env.SUBS_KV.get(USER_PREFIX + token, { type: "json" });
    if (!user) return jsonResponse({ error: "User not found" }, 404);
    const shared = await getShared(env);
    const { bundle } = buildUserBundle(user, shared);
    return jsonResponse(bundle);
  }

  const userMatch = path.match(/^\/admin\/users\/([^/]+)$/);
  if (userMatch) {
    const token = userMatch[1];
    if (!validTokenFormat(token)) return jsonResponse({ error: "Invalid token" }, 400);
    if (method === "GET") {
      const [u, seen] = await Promise.all([
        env.SUBS_KV.get(USER_PREFIX + token, { type: "json" }),
        env.SUBS_KV.get(SEEN_PREFIX + token, { type: "json" }),
      ]);
      if (!u) return jsonResponse({ error: "User not found" }, 404);
      return jsonResponse({ token, subscription_url: `${url.origin}/sub/${token}`, user: u, last_seen: seen || null });
    }
    if (method === "PUT") {
      const prev = await env.SUBS_KV.get(USER_PREFIX + token, { type: "json" });
      if (!prev) return jsonResponse({ error: "User not found" }, 404);
      const parsed = await readJsonBody(request);
      if (parsed.error) return jsonResponse({ error: parsed.error }, parsed.status);
      const patch = pickAllowed(parsed.data, ALLOWED_USER_KEYS);
      const next = { ...prev, ...patch, updated_at: new Date().toISOString() };
      if (!Array.isArray(next.profiles)) next.profiles = [];
      await env.SUBS_KV.put(USER_PREFIX + token, JSON.stringify(next));
      return jsonResponse({ ok: true, token, subscription_url: `${url.origin}/sub/${token}`, user: next });
    }
    if (method === "DELETE") {
      await Promise.all([
        env.SUBS_KV.delete(USER_PREFIX + token),
        env.SUBS_KV.delete(SEEN_PREFIX + token),
      ]);
      return jsonResponse({ ok: true, deleted: token });
    }
    return jsonResponse({ error: "Method not allowed" }, 405);
  }

  return jsonResponse({ error: "Not found" }, 404);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/health" && request.method === "GET") {
      return jsonResponse({ ok: true, service: "obhod-subs" });
    }
    if ((url.pathname === "/admin" || url.pathname === "/admin/") && request.method === "GET") {
      return new Response(ADMIN_HTML, { status: 200, headers: ADMIN_HTML_HEADERS });
    }
    const subMatch = url.pathname.match(/^\/sub\/([^/]+)$/);
    if (subMatch && request.method === "GET") {
      return handlePublicSub(request, env, ctx, subMatch[1]);
    }
    if (url.pathname.startsWith("/admin/")) {
      return handleAdmin(request, env, url);
    }
    return jsonResponse({ error: "Not found" }, 404);
  },
};
