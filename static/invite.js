(function (root) {
  "use strict";
  const prefix = "/storage/v1/object/sign/ruka-friends/";
  const options = { cache: "no-store", credentials: "omit", redirect: "error", referrerPolicy: "no-referrer" };

  function parse(value) {
    const url = new URL(value);
    if (url.protocol !== "https:" || !/^[a-z0-9]+\.supabase\.co$/.test(url.hostname) ||
        url.username || url.password || url.port || url.hash || !url.searchParams.get("token")) {
      throw new Error("Invalid invitation");
    }
    return url;
  }

  const directory = "https://unkvbzkhjlcacervpcpw.supabase.co/storage/v1/object/public/ruka-codes/";
  const bytes = value => new TextEncoder().encode(value);

  async function resolve(value, request) {
    if (/^https?:/i.test(value)) return value; // Legacy signed invitations
    const raw = value.trim().toUpperCase().replace(/[\s-]/g, "").replace(/^RUKA(?=.{16}$)/, "");
    if (!/^[A-HJ-NP-Z2-9]{16}$/.test(raw)) throw new Error("Invalid invitation code");
    const subtle = root.crypto.subtle;
    const hash = await subtle.digest("SHA-256", bytes("ruka-lookup-v1:" + raw));
    const name = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
    const response = await request(directory + name + ".bin?check=" + Date.now(), options);
    if (!response.ok) throw new Error("Code unavailable");
    const data = new Uint8Array(await response.arrayBuffer());
    if (data.length < 29 || data.length > 8192) throw new Error("Invalid invitation");
    const iv = data.slice(0, 12);
    const info = bytes("ruka-catalog-v1");
    const seed = await subtle.importKey("raw", bytes(raw), "HKDF", false, ["deriveKey"]);
    const key = await subtle.deriveKey({name:"HKDF", hash:"SHA-256", salt:iv, info}, seed,
                                       {name:"AES-GCM", length:256}, false, ["decrypt"]);
    const plain = await subtle.decrypt({name:"AES-GCM", iv, additionalData:info}, key, data.slice(12));
    return new TextDecoder().decode(plain);
  }

  async function read(link, request) {
    const url = parse(await resolve(link, request));
    const group = url.pathname.split("/").at(-2);
    if (!/^[a-f0-9]{32}$/.test(group) || url.pathname !== prefix + group + "/library.json") {
      throw new Error("Invalid catalog");
    }
    url.searchParams.set("check", String(Date.now()));
    const response = await request(url.href, options);
    if (!response.ok) throw new Error("Invite unavailable");
    const { tracks, expires } = await response.json();
    if (!Number.isSafeInteger(expires) || expires * 1000 <= Date.now()) throw new Error("Invite expired");
    return tracks.map((track, index) => {
      const audio = parse(track.instrumental_url);
      if (audio.origin !== url.origin || audio.pathname !== prefix + group + "/" + index + ".mp3") {
        throw new Error("Unexpected audio location");
      }
      return { id: "invite_" + group + "_" + index, title: String(track.title).slice(0, 120),
               instrumental_url: audio.href, privateInvite: true };
    });
  }
  root.RukaInvite = { read, options };
})(globalThis);
