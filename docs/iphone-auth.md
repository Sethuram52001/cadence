# Can Cadence renew access while your iPhone is locked?

The phone gets a temporary pass to read the private feed. Supabase also
gives it a renewal credential. Each time the phone asks for fresh access,
it must keep the replacement credential for next time. This test forces
renewal on every Shortcut run, so you can test twice in a few minutes.

## Before you start

- Complete the [trial setup and publication](apple-notes.md#set-up-a-dedicated-trial-project)
  first. Have a **confirmed, dedicated reader** email and password, the
  project reference (the part before .supabase.co), and the publishable
  key ready. Use a test project and non-sensitive brief. The password
  flow needs email/password sign-in enabled.
- This optional test uses [Scriptable](https://scriptable.app/) for
  [Keychain storage](https://scriptable.app/docs/reference/keychain/).
  Only use it if you trust the app and scripts you run in it. Other
  scripts in the app could access the same key. Do not use a personal
  admin login or the publisher. No password or token belongs in the
  script, Shortcut, screenshots or messages.
- The diagnostic reads the newest file and returns only a timestamp,
  filename and status. It makes no Notes changes. It does not hand
  credentials to the full delivery Shortcut.

## One-time setup while unlocked

1. Install Scriptable on the iPhone. Copy the contents of
   [Cadence Auth Check.js](../tools/iphone/Cadence%20Auth%20Check.js) to
   a new script using **+** in Scriptable. Name it **Cadence Auth Check**.
2. Press Play inside Scriptable. Fill in the four fields and tap **Sign in**.
   Expect **PASS signed in and read** with the filename. The script keeps
   only the project reference, publishable key and renewal credential in
   Keychain. It does not save the password. Signing in replaces the
   previous local session even if the new sign-in fails.
3. Open Shortcuts, create a shortcut named **Test Cadence**, and add
   Scriptable’s **Run Script** action. Select **Cadence Auth Check**.
   Turn off **Run in App** or **Show When Run** if offered. Add **Show
   Notification** using the Run Script output as its message.
4. Run **Test Cadence** manually. Allow necessary permissions, including
   notifications. Expect **PASS renewed and read**. If the sign-in form
   reappears, check the action runs in the background. Do not proceed
   until this step passes.

## Two locked tests

1. In Shortcuts, enable **Allow Running When Locked** under the shortcut’s
   Privacy settings. Create a **Time of Day** automation for five minutes
   from now. Choose **Run Immediately** and select **Test Cadence**.
   Repeat for ten minutes from now. Avoid overlapping runs.
2. Turn the Mac off. Leave the iPhone online, lock it and keep it away
   from Face ID. Leave it locked until both times have passed.
3. Check Notification Center for **two PASS renewed and read** results
   with distinct times matching the schedule. The script prints UTC.
   A result timestamped only after you unlocked is inconclusive.
4. For stronger evidence, leave one daily automation enabled past the
   original access lifetime and check again tomorrow. Disable pickup for
   three days, then repeat. This checks renewal after a gap. Test
   [backlog and Notes creation](apple-notes.md#acceptance-checks-on-the-device)
   separately. The probe reads only the newest brief.

| What you see | What to check |
| --- | --- |
| No result | Check notification settings and Focus. Try the same schedule with a plain notification to isolate the trigger. |
| FAIL Keychain save | Stop the automation and sign in again. The replacement credential could not be saved. |
| FAIL Keychain | Run the Shortcut unlocked. If only locked runs fail, the credential may be unavailable while locked. Stop here and retain secure storage. |
| FAIL renewal | Check network and reader session. If revoked, sign in again inside Scriptable. Never paste the token into Shortcuts. |
| FAIL list, no visible daily brief, or download | Verify the reader UUID, private bucket, dated file, and policies with the publisher. |
| PASS but no Apple Note | Expected for this diagnostic. Test Notes actions separately. |

For a negative check revoke the trial reader session in Supabase and
confirm the next forced renewal fails. Remove the test automations.
Run the script in Scriptable and choose **Forget trial session** to clear
local credentials. Local removal alone does not revoke server access.

References include [Apple automation settings](https://support.apple.com/guide/shortcuts/add-automations-apdfbdbd7123/ios),
[Supabase session rotation](https://supabase.com/docs/guides/auth/sessions),
[Scriptable requests](https://scriptable.app/docs/reference/request/)
and [Shortcut output](https://scriptable.app/docs/reference/script/).
