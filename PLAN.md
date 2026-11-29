# Linux remote control from Android

## First release

An installed Android app pairs with a Linux desktop companion over the same Wi-Fi. The phone shows one live desktop display and lets you move the pointer, left- and right-click, drag, scroll, and type into the focused Linux app. The keyboard includes Enter, Backspace, Escape, and arrow keys. One phone controls the computer at a time.

## How pairing and control work

1. Start the companion on the computer. It displays a QR code and a manual pairing option.
2. In the Android app, scan the QR code or enter the address and pairing details shown on the computer. The app verifies the companion’s identity before sending the one-time pairing code, then waits for the computer user to approve the connection.
3. Open the live view. Tap the screen to click at that point or switch to touchpad mode for relative cursor movement. Open the phone keyboard to type into the active Linux window.
4. Disconnect from either device. The companion clears the session, stops capture, and releases any held inputs. The same cleanup runs if the connection times out or the desktop revokes permission.

## Implementation plan

| Stage | Work | Completion check |
| --- | --- | --- |
| 1. Pairing | Build the Android pairing screen and the desktop companion’s setup screen. Use TLS with certificate pinning through the QR code or manual fingerprint verification, an expiring single-use code, and local approval. | A phone on the same Wi-Fi can pair. Wrong and expired codes, a mismatched certificate, and rejected approvals grant no access. |
| 2. X11 | Capture the selected display with FFmpeg and send pointer and keyboard events through XTest. Run the companion as the logged-in user. | An integration client can receive frames and use the paired session to click, drag, scroll, and type into an X11 editor. |
| 3. Android controls | Build the live view, touchpad, keyboard, and connection controls. Preserve the desktop aspect ratio and map touches to the shared display. Keep video processing independent of input so a slow frame does not delay a click. | Verify portrait and landscape operation, accurate clicks, long-press and drag behavior, and keyboard input while the live feed is running. |
| 4. Wayland | Use the XDG Desktop Portal’s RemoteDesktop and ScreenCast interfaces for desktop consent, input, and display selection. Capture the authorized display through PipeWire. Detect which capabilities each portal backend provides. | Verify the same phone controls on GNOME and KDE Wayland sessions. Confirm that denying or revoking desktop permission ends access and that unavailable capabilities are reported during setup. |
| 5. Release and verification | Package an installable Android APK and a Linux companion with setup instructions. Test on a physical Android phone over Wi-Fi. | Verify fresh setup, connection loss and re-pairing, disconnect from either side, screen edges, and text with spaces, punctuation, line breaks, and non-ASCII characters. List the Linux desktops and versions tested. |

Wayland compatibility depends on the desktop’s installed portal backend. GNOME and KDE are the first Wayland verification targets. The companion will check the current session and report what it can share and control. [RemoteDesktop portal](https://github.com/flatpak/xdg-desktop-portal/blob/main/data/org.freedesktop.portal.RemoteDesktop.xml) · [ScreenCast portal](https://github.com/flatpak/xdg-desktop-portal/blob/main/data/org.freedesktop.portal.ScreenCast.xml)

## Later releases

Possible additions include monitor switching, clipboard sync, media controls, and more shortcuts. [Plan for pairing over the internet](INTERNET-PAIRING-PLAN.md)
