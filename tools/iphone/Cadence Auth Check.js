// Scriptable for iPhone. Run inside the app once, then from Shortcuts.
// Never paste credentials into this script.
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

async function check() {
  let settings, grant, body
  if (config.runsInApp) {
    const prompt = new Alert()
    prompt.title = "Cadence trial reader only"
    prompt.addTextField("Project reference")
    prompt.addTextField("sb_publishable_…")
    prompt.addTextField("Reader email")
    prompt.addSecureTextField("Reader password")
    prompt.addAction("Sign in")
    prompt.addAction("Forget trial session")
    prompt.addCancelAction("Cancel")
    const choice = await prompt.presentAlert()
    if (choice < 0) return "Cancelled"
    if (Keychain.contains(slot)) Keychain.remove(slot)
    if (choice === 1) {
      return "Local session removed"
    }
    settings = {project: prompt.textFieldValue(0).trim(), key: prompt.textFieldValue(1).trim()}
    grant = "password"
    body = {email: prompt.textFieldValue(2).trim(), password: prompt.textFieldValue(3)}
  } else {
    if (!Keychain.contains(slot)) return "FAIL Keychain or setup missing"
    settings = JSON.parse(Keychain.get(slot))
    grant = "refresh_token"
    body = {refresh_token: settings.refresh}
  }
  stage = "project setup"
  if (!/^[a-z0-9]{1,63}$/.test(settings.project) || !/^sb_publishable_[\w-]+$/.test(settings.key)) {
    throw new Error()
  }
  stage = grant === "password" ? "sign-in" : "renewal"
  const session = JSON.parse(await request(settings, "/auth/v1/token?grant_type=" + grant, body))
  if (!session.access_token || !session.refresh_token) throw new Error()
  stage = "Keychain save"
  settings.refresh = session.refresh_token
  Keychain.set(slot, JSON.stringify(settings))
  if (Keychain.get(slot) !== JSON.stringify(settings)) throw new Error()

  stage = "list"
  const rows = JSON.parse(await request(settings, "/storage/v1/object/list/cadence-briefs",
    {prefix:"daily", limit:1, offset:0, sortBy:{column:"name", order:"desc"}}, session.access_token))
  if (!Array.isArray(rows) || !rows.length || !rows[0].id ||
      !/^\d{4}-\d{2}-\d{2}\.md$/.test(rows[0].name)) return "FAIL no visible daily brief"
  stage = "download"
  const name = rows[0].name
  const brief = await request(settings, "/storage/v1/object/authenticated/cadence-briefs/daily/" + name,
                              null, session.access_token)
  if (!brief.startsWith("# Technology Brief\n")) return "FAIL unexpected file"
  return "PASS " + (grant === "password" ? "signed in" : "renewed") + " and read " + name
}

let result
try {
  result = await check()
} catch {
  result = "FAIL " + stage
  if (stage === "Keychain save") result += " — sign in again"
}
result += " at " + new Date().toISOString()
if (config.runsInApp) {
  const message = new Alert()
  message.title = result
  message.addAction("OK")
  await message.presentAlert()
} else {
  Script.setShortcutOutput(result)
}
Script.complete()
