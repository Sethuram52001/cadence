// Standalone Scriptable pickup. Uses the session created by Cadence Auth Check.
const slot = "cadence.auth-check.reader.v1"
let stage = "Keychain"

async function request(settings, path, body, token) {
  const req = new Request("https://" + settings.project + ".supabase.co" + path)
  req.timeoutInterval = 12
  req.onRedirect = () => null
  req.headers = {
    apikey: settings.key,
    ...(token ? {Authorization: "Bearer " + token} : {}),
    ...(body ? {"Content-Type": "application/json"} : {})
  }
  if (body) {
    req.method = "POST"
    req.body = JSON.stringify(body)
  }
  const text = await req.loadString()
  if (req.response.statusCode !== 200) {
    stage += " HTTP " + req.response.statusCode
    throw new Error()
  }
  return text
}

async function pickup() {
  stage = "Notes titles input (run from the Cadence Shortcut)"
  const input = args.shortcutParameter
  if (typeof input !== "string" || input.split(/\r?\n/, 1)[0] !== "Cadence") throw new Error()
  const existing = new Set(input.split(/\r?\n/).map(line => line.trim()))
  stage = "Keychain"
  if (!Keychain.contains(slot)) throw new Error()
  const settings = JSON.parse(Keychain.get(slot))
  if (!/^[a-z0-9]{1,63}$/.test(settings.project) ||
      !/^sb_publishable_[\w-]+$/.test(settings.key) || !settings.refresh) throw new Error()
  stage = "renewal"
  const session = JSON.parse(await request(settings, "/auth/v1/token?grant_type=refresh_token",
    {refresh_token: settings.refresh}))
  if (!session.access_token || !session.refresh_token) throw new Error()
  stage = "Keychain save"
  settings.refresh = session.refresh_token
  Keychain.set(slot, JSON.stringify(settings))
  if (Keychain.get(slot) !== JSON.stringify(settings)) throw new Error()
  const editions = [
    {prefix: "daily", heading: "Technology Brief"},
    {prefix: "weekly", heading: "Weekly Engineering Reads"}
  ]
  const warnings = new Set()
  const missing = []
  for (const {prefix, heading} of editions) {
    try {
      for (let offset = 0; ; offset += 50) {
        stage = "list " + prefix
        const page = JSON.parse(await request(settings, "/storage/v1/object/list/cadence-briefs",
          {prefix, limit:50, offset, sortBy:{column:"name", order:"asc"}}, session.access_token))
        if (!Array.isArray(page) || page.length > 50) throw new Error()
        for (const {name, id} of page) {
          if (!id || !/^\d{4}-\d{2}-\d{2}\.md$/.test(name)) continue
          const title = heading + " " + name.slice(0, -3)
          if (existing.has(title)) continue
          existing.add(title)
          missing.push({prefix, heading, name, title})
        }
        if (page.length < 50) break
      }
    } catch {
      warnings.add(stage)
    }
  }
  missing.sort((a, b) => a.name.localeCompare(b.name))
  const briefs = []
  for (const {prefix, heading, name, title} of missing) {
    try {
      stage = "download " + prefix
      const brief = await request(settings,
        "/storage/v1/object/authenticated/cadence-briefs/" + prefix + "/" + name,
        null, session.access_token)
      const header = "# " + heading
      if (!brief.startsWith(header + "\n")) throw new Error()
      briefs.push(title + brief.slice(header.length))
    } catch {
      warnings.add(stage)
    }
  }
  if (warnings.size) {
    stage = [...warnings].join(", ")
    if (!briefs.length) throw new Error()
    console.log("Cadence incomplete during " + stage)
    return {briefs, warnings: [...warnings]}
  }
  return {briefs}
}

try {
  Script.setShortcutOutput(await pickup())
} catch {
  throw new Error("Cadence stopped during " + stage)
}
Script.complete()
