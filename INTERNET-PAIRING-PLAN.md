# Relay pairing over the internet

## What the user can do

Pair the Android app with a Linux computer from a different Wi-Fi network or while using mobile data. The computer must be awake, online, and running the Relay companion. Keep **Same Wi-Fi** available for direct local pairing and add **Over the internet** for remote pairing.

| Situation | User flow |
| --- | --- |
| First-time pairing from another network | In the companion, enable **Internet access** and create an expiring invitation. Share it with the phone user through a trusted channel. They open or paste it into Relay and send a request. Someone at the computer reviews the request and selects **Approve**. |
| Reconnecting to your own computer while away | Pair before leaving and choose **Remember this phone** on the computer. On the phone, select the saved computer. The computer owner can explicitly allow unattended reconnects for that phone where the desktop supports the required permissions. |
| Stopping access | End the active session from either device. On the computer, remove a remembered phone or turn off **Internet access** to revoke remote access immediately. |

Wayland can require the computer user to approve a screen-sharing or input session through the desktop’s own prompt, even when Relay has already remembered the phone. The companion should surface that prompt as **Waiting for desktop permission**. Verify unattended behavior per supported desktop before advertising it.

## Connection and security

- Host a public relay that accepts outbound connections from the companion and the Android app over HTTPS and secure WebSockets. This lets both devices connect from behind home routers and mobile networks without configuring router port forwarding.
- Use the relay to match an authorized invitation or a remembered device to the online companion. Set up an end-to-end encrypted channel with a standard TLS implementation and verify the companion’s identity against the fingerprint in the invitation. The relay forwards encrypted payloads and handles the connection metadata needed to route them.
- Generate an unguessable, single-use internet invitation in the companion and expire it after a short window. Send the invitation proof through the encrypted channel to the companion. Keep the current six-digit code for the existing local flow.
- Give the companion a persistent identity. For remembered phones, store a device key in Android Keystore and record the approved public key in the companion. Require proof of that key for each reconnect and provide a desktop list of devices with a **Remove** action.
- Expire idle sessions, limit pairing attempts and relay usage, and show the computer owner when a remote session is active. Close capture and release held inputs on disconnect once those features are available.

## Build and verification order

| Stage | Work | Completion check |
| --- | --- | --- |
| 1. Internet pairing | Add the relay service and **Over the internet** screens, the companion’s invitation and approval flow, and encrypted session setup. | A physical Android phone on mobile data can pair with a Linux companion on a separate home network. Check that expired and reused invitations, a mismatched computer identity, and a declined request grant no session. |
| 2. Remembered devices | Add device keys, saved computers, reconnect, approval settings, and revocation. | A remembered phone can reconnect after the app or companion restarts. Removing it or turning off internet access closes the session and blocks reconnect. Verify what each Linux desktop allows when no one is present. |
| 3. Internet remote controls | Carry live screen viewing, mouse events, and typing over the approved session as the Linux capture and input features become available. | Test across home Wi-Fi and mobile data. Check latency, bandwidth, and behavior during network loss on the supported Linux sessions. Verify desktop permission prompts and that a dropped connection stops input and capture. |

The first deliverable is cross-network pairing with the same Android app and a redesigned companion flow. Live screen viewing, mouse control, and typing depend on the separate Linux capture and input milestones. [Linux implementation plan](PLAN.md)
