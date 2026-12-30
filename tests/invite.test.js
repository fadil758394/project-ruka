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
