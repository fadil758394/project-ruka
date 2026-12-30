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

  async function read(link, request) {
    const url = parse(link);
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
