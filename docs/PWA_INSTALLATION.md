# PWA installation and offline access

Household Six provides a web manifest, standalone display mode, responsive layout and a service worker that caches only the public application shell. Household records remain unavailable offline unless an adult or child member explicitly enrolls a personal, trusted browser and unlocks the offline vault with its separate passphrase.

The opt-in vault is read-only, bound to the enrolled member and household, and limited to shopping lists, a 61-day calendar window, chores/tasks through the next seven days and two weeks of planned meals. It expires after 7, 14 or 30 days and locks after 15 minutes idle or when manually locked. It never stores budgets, emergency or medical records, private documents or arbitrary household data. Offline completion intents use a separate small, member-keyed queue; replay waits for the same account and checks household/member identity on the server.

Do not enable the vault on a shared wall display or a shared family device. Browser storage is not strong protection from someone with full access to an unlocked device. The server cannot revoke a vault while its device is disconnected; on reconnection, the app checks the session and clears a revoked account's snapshot. See [Security](SECURITY.md) and [Known limitations](KNOWN_LIMITATIONS.md).

## Add to the iPhone or iPad home screen

1. Open the household's trusted HTTPS URL in Safari.
2. Tap **Share**, choose **Add to Home Screen**, edit the name if desired, then tap **Add**.
3. Sign in and use the site normally. Offline vault enrollment is a separate opt-in in **Settings → Trusted-device offline access**.

Physical installation and rendering have not been verified on an iPhone or iPad. iOS may limit screen wake, background execution and browser fullscreen. Web Push is not implemented; an isolated LAN-only iPhone cannot receive background push without Apple's push infrastructure. The app's local in-app reminders appear when the household page is open and connected.
