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
  const rows = []
  for (let offset = 0; ; offset += 50) {
    stage = "list"
    const page = JSON.parse(await request(settings, "/storage/v1/object/list/cadence-briefs",
      {prefix:"daily", limit:50, offset, sortBy:{column:"name", order:"asc"}}, session.access_token))
    if (!Array.isArray(page) || page.length > 50) throw new Error()
    rows.push(...page)
    if (page.length < 50) break
  }
  const briefs = []
  for (const {name, id} of rows) {
    if (!id || !/^\d{4}-\d{2}-\d{2}\.md$/.test(name)) continue
    const title = "Technology Brief " + name.slice(0, -3)
    if (existing.has(title)) continue
    existing.add(title)
    stage = "download"
    const brief = await request(settings, "/storage/v1/object/authenticated/cadence-briefs/daily/" + name,
                                null, session.access_token)
    if (!brief.startsWith("# Technology Brief\n")) throw new Error()
    briefs.push(brief.replace(/^# Technology Brief/, title))
  }
  return {briefs}
}

try {
  Script.setShortcutOutput(await pickup())
} catch {
  throw new Error("Cadence stopped during " + stage)
}
Script.complete()
