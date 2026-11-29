# Relay UI redesign plan

## Reference analysis

The Hume reference uses charcoal backgrounds, translucent panels with fine borders, and a bright orange action anchored near the bottom of the screen. The soft highlights give the panels depth. The orange action stays easy to find because most other controls use neutral colors, compact line icons, and short labels.

Relay can use the same visual cues in a layout built around connecting to a computer and controlling it from a phone. Use charcoal instead of the current violet background and reserve orange for the action that advances the flow.

## Visual direction

| Element | Proposed treatment |
| --- | --- |
| Background | Deep graphite `#151517` with a soft slate highlight at the top. |
| Panels | Charcoal `#26272A` surfaces with subtle gradients, fine light borders, and rounded corners. Keep labels and controls legible over the panel. |
| Primary action | A wide orange pill in `#FF5C1A` with a dark label. Position it within reach above Android’s bottom navigation area. |
| Typography and icons | Off-white headings, muted gray helper text, and simple outline icons paired with labels. Use Android’s system typeface. |
| Connection status | A small icon and a clear label such as “Waiting for approval,” “Connected,” or “Disconnected.” Use color as a secondary cue. |

## Screen plan

| Screen | Proposed layout |
| --- | --- |
| Pair your computer | Relay header, a Wi-Fi status label, and a single glass panel that shows where to find the QR code. Place **Scan QR code** in the orange footer and **Enter details manually** as a secondary action. |
| Scanner and manual entry | Give the camera a clear scan frame with a short instruction. The manual form shows **Computer address**, **Computer ID**, and **Pairing code** in the order they appear in the companion. Put validation messages next to the relevant fields and keep the main action reachable with the keyboard open. |
| Approval and connected | Show the approval step in a focused status card with **Cancel pairing** available. After approval, show the computer name and connection status with a visible **Disconnect** action. Provide a recovery action when the code expires or the computer cannot be reached. |
| Remote controls | Give the desktop feed the largest area and add a fullscreen action for landscape use. Below it, place a **Screen / Touchpad** switch, a keyboard button, and mouse actions that appear in touchpad mode. Keep connection status and disconnect accessible. This screen is a design preview until live viewing and input are implemented. |
| Linux companion | Match the graphite, orange, and typography. Keep the QR on a bright background with a clear margin, put manual details next to it, and show explicit **Approve** and **Decline** actions when the phone requests pairing. |

## Implementation order

1. Update the interactive preview with the redesigned pairing, approval, and connected states. Include the remote-control concept with a sample desktop.
2. Apply the new Android styles to the working pairing flow. Test QR scanning, manual entry, camera permission denial, an expired code, approval, and disconnect.
3. Apply the same visual style to the Linux companion. Verify both pairing methods with the updated screens and check that the QR code scans clearly.
4. Connect the redesigned remote controls to live capture and input as those features are implemented.

Review the Android layout on a small screen, with larger system text, and with the keyboard open. Use at least 48 dp for touch targets and check that important text and status labels remain readable on the dark panels.
