const assert = require("node:assert/strict");
const test = require("node:test");
require("../static/invite.js");
const base = "https://demo.supabase.co/storage/v1/object/sign/ruka-friends/" + "a".repeat(32) + "/";
const link = base + "library.json?token=example";
const audio = base + "0.mp3?token=example";
const reply = url => async (_, opts) => {
  assert.equal(opts.cache, "no-store");
  assert.equal(opts.credentials, "omit");
  assert.equal(opts.redirect, "error");
  return { ok: true, json: () => ({ expires: Math.ceil(Date.now()/1000)+3600, tracks: [
    {title:"Test", instrumental_url:url, original_url:"private", published_by:"private", vocals_url:"private"}
  ] }) };
};

test("only approved fields are used", async () => {
  const [track] = await RukaInvite.read(link, reply(audio));
  assert.deepEqual(Object.keys(track).sort(), ["id","instrumental_url","privateInvite","title"]);
});
test("reject untrusted, public, unrelated or expired links", async () => {
  for (const bad of [link.replace("https:", "http:"), link.replace(".co/",".co.example/"),
                     link.replace("/sign/", "/public/"), link.split("?")[0]]) {
    await assert.rejects(RukaInvite.read(bad, reply(audio)), /Invalid/);
  }
  for (const bad of [audio.replace("demo.", "other."), audio.replace("aaaa", "bbbb")]) {
    await assert.rejects(RukaInvite.read(link, reply(bad)), /Unexpected/);
  }
  await assert.rejects(RukaInvite.read(link, async () => ({ok:false})), /unavailable/);
});
test("expired catalog cannot be replayed", async () => {
  await assert.rejects(RukaInvite.read(link, async () => ({
    ok:true, json:() => ({expires: 1, tracks: []})
  })), /expired/);
});

test("codes use an encrypted lookup and accept spaces, lowercase and optional prefix", async () => {
  const raw = "ABCDEFGHJKLM2345";
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const info = Buffer.from("ruka-catalog-v1");
  const seed = await crypto.subtle.importKey("raw", Buffer.from(raw), "HKDF", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({name:"HKDF", hash:"SHA-256", salt:iv, info}, seed,
    {name:"AES-GCM", length:256}, false, ["encrypt"]);
  const encrypted = await crypto.subtle.encrypt({name:"AES-GCM", iv, additionalData:info}, key, Buffer.from(link));
  const payload = Buffer.concat([iv, Buffer.from(encrypted)]);
  const request = async (url, opts) => {
    if (url.startsWith(base)) return reply(audio)(url, opts);
    assert.match(new URL(url).pathname, /^\/storage\/v1\/object\/public\/ruka-codes\/[0-9a-f]{64}\.bin$/);
    assert.equal(opts.cache, "no-store");
    assert.ok(!url.includes(raw));
    return {ok:true, arrayBuffer:async () => payload};
  };
  for (const code of ["RUKA-ABCD-EFGH-JKLM-2345", "abcd efgh jklm 2345", raw]) {
    assert.equal((await RukaInvite.read(code, request))[0].title, "Test");
  }
  payload[13] ^= 1;
  await assert.rejects(RukaInvite.read(raw, request));
  await assert.rejects(RukaInvite.read("RUKA-NOPE", request), /Invalid/);
});

test("shared captions, timing and pitch bars survive the private catalog", async () => {
  const read = data => RukaInvite.read(link, async () => ({
    ok:true, json:() => ({expires:Math.ceil(Date.now()/1000)+60,
      tracks:[{title:"Test",instrumental_url:audio,...data}]})
  }));
  const [track] = await read({lrc:"[00:00.20]Test",lrc_offset:-0.5,guide_v1:[[120,720,69]]});
  assert.equal(track.lrc,"[00:00.20]Test");
  assert.equal(track.lrc_offset,-0.5);
  assert.deepEqual(track.guide,[{start:0.12,end:0.72,midi:69}]);
  for (const bad of [[[100,0,68]], [[0,100,120]], [[0,200,65],[10,20,67]], "bad"]) {
    const [legacy] = await read({lrc:[], guide_v1:bad});
    assert.equal(legacy.guide, undefined);
    assert.equal(legacy.lrc, undefined);
    assert.equal(legacy.instrumental_url, audio);
  }
});
