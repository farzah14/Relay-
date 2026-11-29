import argparse
from contextlib import nullcontext
import os
import subprocess
import tempfile
import threading
import tkinter as tk
from urllib.parse import urlencode

import qrcode

from internet import InternetConfig, InternetInvitation
from server import Pairing, PairingServer, default_address, make_identity, private_address


BACKGROUND = "#151517"
CARD = "#26272a"
INSET = "#1c1d20"
LINE = "#494a4e"
WHITE = "#f5f4f2"
MUTED = "#bebcb9"
ACCENT = "#ff5c1a"
GREEN = "#9bd9b5"


def label(parent, value, size, *, color=WHITE, bold=False, background=BACKGROUND, font="sans-serif", **options):
    return tk.Label(
        parent, text=value, bg=background, fg=color,
        font=(font, size, "bold" if bold else "normal"),
        anchor="w", justify="left", **options,
    )


def button(parent, value, action, *, primary=False):
    return tk.Button(
        parent, text=value, command=action,
        font=("sans-serif", 10, "bold"), cursor="hand2",
        padx=16, pady=9, borderwidth=0, highlightthickness=1,
        highlightbackground=ACCENT if primary else LINE, highlightcolor="#ff955e",
        bg=ACCENT if primary else INSET, fg=BACKGROUND if primary else WHITE,
        activebackground="#ff8247" if primary else "#383a3e",
        activeforeground=BACKGROUND if primary else WHITE,
    )


def brand_mark(parent):
    mark = tk.Canvas(parent, width=40, height=40, bg="#3a302c", highlightthickness=0)
    for points in (
        (48, 32, 38, 32, 31, 32, 31, 39, 31, 50, 31, 57, 38, 57, 44, 57),
        (60, 76, 70, 76, 77, 76, 77, 69, 77, 58, 77, 51, 70, 51, 64, 51),
    ):
        mark.create_line(*(value * 0.37 for value in points), fill="#ff7739", width=2.6, capstyle="round", smooth=True)
    mark.create_line(17, 24, 23, 16, fill="#ffc09e", width=2.6, capstyle="round")
    return mark


class Desktop:
    def __init__(self, root, pairing, address, fingerprint, internet_config=None, context=None):
        self.root = root
        self.pairing = pairing
        self.address = address
        self.fingerprint = fingerprint
        self.internet_config = internet_config
        self.context = context
        self.invite = None
        self.invite_window = None
        self.view = None
        self.timer = None
        self.tick_job = None
        root.title("Relay · Linux Companion")
        root.configure(bg=BACKGROUND)
        shell = tk.Frame(root, bg=BACKGROUND, padx=32, pady=24)
        shell.pack(fill="both", expand=True)
        bar = tk.Frame(shell, bg=BACKGROUND)
        bar.pack(fill="x", pady=(0, 21))
        brand_mark(bar).pack(side="left")
        label(bar, "Relay", 16, bold=True).pack(side="left", padx=10)
        self.status = label(
            bar, "", 10, color=MUTED, background=INSET, bold=True, padx=12, pady=5,
            highlightthickness=1, highlightbackground=LINE,
        )
        self.status.pack(side="right")
        button(bar, "Over the internet", self.show_internet).pack(side="right", padx=(0, 10))

        self.title = label(shell, "", 26, bold=True)
        self.title.pack(fill="x")
        self.description = label(shell, "", 11, color=MUTED)
        self.description.pack(fill="x", pady=(4, 18))
        self.content = tk.Frame(shell, bg=CARD, padx=20, pady=14, highlightthickness=1, highlightbackground=LINE)
        self.content.pack(fill="both", expand=True)
        self.tick()
        root.bind("<Destroy>", self.stop_ticking, add="+")
        root.update_idletasks()
        root.minsize(max(710, shell.winfo_reqwidth()), max(510, shell.winfo_reqheight()))

    def tick(self):
        state = self.pairing.snapshot()
        view = (state["connected"], state["pending"], state["code"], state["locked"], bool(state["seconds"]))
        if view != self.view:
            self.view = view
            self.render(state)
        if self.timer:
            minutes, seconds = divmod(state["seconds"], 60)
            self.timer.configure(text=f"Code expires in {minutes}:{seconds:02d}")
        if self.invite_window and self.invite_window.winfo_exists():
            self.update_invitation(state)
        self.tick_job = self.root.after(250, self.tick)

    def stop_ticking(self, event):
        if event.widget is self.root and self.tick_job:
            self.root.after_cancel(self.tick_job)
            if self.invite:
                self.invite.close()

    def render(self, state):
        for child in self.content.winfo_children():
            child.destroy()
        self.timer = None
        if state["connected"]:
            self.header("Phone paired", "Your phone and computer are connected.", "●  Paired", GREEN)
            label(self.content, "Connected device", 10, background=CARD, color=MUTED).pack(fill="x", pady=(0, 6))
            label(self.content, state["connected"], 18, background=CARD, bold=True, wraplength=560).pack(fill="x")
            button(self.content, "Disconnect phone", self.pairing.disconnect).pack(anchor="w", pady=(20, 0))
        elif state["pending"]:
            request_id, device, peer = state["pending"]
            self.header("Approve this phone?", "Check the device before you allow it to pair.", "●  Approval requested", "#ff9a6d")
            label(self.content, device, 18, background=CARD, bold=True, wraplength=560).pack(fill="x")
            label(self.content, peer, 11, background=CARD, color=MUTED).pack(fill="x", pady=(4, 16))
            actions = tk.Frame(self.content, bg=CARD)
            actions.pack(anchor="w")
            button(actions, "Approve", lambda: self.pairing.decide(request_id, True), primary=True).pack(side="left")
            button(actions, "Decline", lambda: self.pairing.decide(request_id, False)).pack(side="left", padx=8)
        elif self.address:
            self.header("Pair your Android phone", "Open Relay on your phone and connect both devices to the same Wi-Fi.", "○  Ready to pair", MUTED)
            if state["locked"] or not state["seconds"]:
                label(self.content, "Get a fresh pairing code", 18, background=CARD, bold=True).pack(fill="x")
                button(self.content, "Generate a code", self.pairing.refresh, primary=True).pack(anchor="w", pady=(12, 0))
            else:
                self.show_code(state["code"])
        else:
            self.header("Pair your Android phone", "Use an invitation to pair from your Android phone.", "○  Ready to pair", MUTED)
            button(self.content, "Over the internet", self.show_internet, primary=True).pack(anchor="w")

    def header(self, title, description, status, color):
        self.title.configure(text=title)
        self.description.configure(text=description)
        self.status.configure(text=status, fg=color)

    def show_code(self, code):
        uri = "relay://pair?" + urlencode({
            "address": self.address, "fingerprint": self.fingerprint, "code": code,
        })
        qr = qrcode.QRCode(box_size=1, border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(uri)
        matrix = qr.get_matrix()
        cell = 4
        size = len(matrix) * cell
        scan_panel = tk.Frame(self.content, bg=INSET, padx=12, pady=9, highlightthickness=1, highlightbackground=LINE)
        scan_panel.pack(side="right", padx=(18, 0), anchor="n")
        label(scan_panel, "Scan with Relay", 10, background=INSET, bold=True).pack(fill="x", pady=(0, 8))
        canvas = tk.Canvas(scan_panel, width=size, height=size, bg="white", highlightthickness=0)
        canvas.pack()
        for y, row in enumerate(matrix):
            for x, black in enumerate(row):
                if black:
                    canvas.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell, fill=BACKGROUND, width=0)

        details = tk.Frame(self.content, bg=CARD)
        details.pack(side="left", fill="x", expand=True, anchor="n", padx=(0, 6))
        label(details, "Manual pairing", 12, background=CARD, bold=True).pack(fill="x", pady=(2, 12))
        fingerprint = " ".join(self.fingerprint[i:i + 4].upper() for i in range(0, 16, 4))
        for name, value in (("Computer address", self.address), ("Computer ID", fingerprint), ("Pairing code", code)):
            label(details, name, 10, background=CARD, color=MUTED).pack(fill="x")
            label(details, value, 14, background=CARD, bold=True, font="monospace").pack(fill="x", pady=(2, 10))
        tools = tk.Frame(details, bg=CARD)
        tools.pack(fill="x", pady=(2, 0))
        self.timer = label(tools, "", 9, background=CARD, color=MUTED)
        self.timer.pack(side="left")
        button(tools, "New code", self.pairing.refresh).pack(side="left", padx=8)

    def show_internet(self):
        if self.invite_window and self.invite_window.winfo_exists():
            self.invite_window.deiconify()
            self.invite_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.invite_window = window
        window.title("Relay · Internet pairing")
        window.configure(bg=BACKGROUND)
        window.transient(self.root)
        panel = tk.Frame(window, bg=BACKGROUND, padx=24, pady=22)
        panel.pack(fill="both", expand=True)
        label(panel, "Pair over the internet", 20, bold=True).pack(fill="x")
        if not self.internet_config:
            label(panel, "Configure a hosted relay to create invitations. See the setup guide in README.md.",
                  11, color=MUTED, wraplength=380).pack(fill="x", pady=(10, 18))
            button(panel, "Close", window.destroy).pack(anchor="w")
            return
        window.protocol("WM_DELETE_WINDOW", window.withdraw)
        self.invite_status = label(panel, "", 11, color=MUTED, wraplength=380, width=42)
        self.invite_status.pack(fill="x", pady=(10, 16))
        actions = tk.Frame(panel, bg=BACKGROUND)
        actions.pack(fill="x")
        self.create_button = button(actions, "Create invitation", self.create_invite, primary=True)
        self.copy_button = button(actions, "Copy invitation", self.copy_invite, primary=True)
        self.cancel_button = button(actions, "Cancel invitation", self.cancel_invite)
        self.invite_layout = None
        self.update_invitation(self.pairing.snapshot())

    def create_invite(self):
        state = self.pairing.snapshot()
        if state["connected"] or state["pending"]:
            return
        if self.invite:
            self.invite.close()
        self.invite = InternetInvitation(self.internet_config, self.pairing, self.context, self.fingerprint)
        self.update_invitation(state)

    def copy_invite(self):
        if self.invite and self.invite.snapshot()[0] == "ready":
            self.root.clipboard_clear()
            self.root.clipboard_append(self.invite.invitation)
            self.invite_window.withdraw()

    def cancel_invite(self):
        if self.invite:
            self.invite.close()
        self.update_invitation(self.pairing.snapshot())

    def update_invitation(self, pairing_state):
        if not self.internet_config:
            return
        status, remaining = self.invite.snapshot() if self.invite else ("idle", 0)
        minutes, seconds = divmod(remaining, 60)
        descriptions = {
            "idle": "Create a single-use invitation and send it to the Android phone you want to pair.",
            "starting": "Connecting to the relay service…",
            "ready": f"Copy and share this invitation. It expires in {minutes}:{seconds:02d}.",
            "attached": "A phone opened the invitation. Review its pairing request on your computer.",
            "closed": "The invitation was cancelled.",
            "failed": "Could not connect to the relay. Check its address, registration token, and connection.",
            "ended": "The connection ended. Create a new invitation to pair again.",
            "expired": "The invitation expired. Create a new invitation.",
        }
        self.invite_status.configure(text=descriptions[status])
        busy = bool(pairing_state["pending"] or pairing_state["connected"])
        layout = (status, busy)
        if layout == self.invite_layout:
            return
        self.invite_layout = layout
        for action in (self.create_button, self.copy_button, self.cancel_button):
            action.pack_forget()
        if status in ("starting", "ready", "attached"):
            if status == "ready":
                self.copy_button.pack(side="left", padx=(0, 8))
            self.cancel_button.pack(side="left")
        elif not busy:
            self.create_button.pack(side="left")
        if (status == "attached" and pairing_state["pending"]
                and pairing_state["pending"][2] == "Over the internet"):
            self.invite_window.withdraw()
            self.root.lift()


def main():
    parser = argparse.ArgumentParser(description="Pair an Android phone with this Linux computer.")
    parser.add_argument("--address", help="The private IPv4 address of the computer's Wi-Fi interface")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--relay-url", default=os.environ.get("RELAY_URL"),
                        help="The hosted relay's secure WebSocket origin")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port between 1 and 65535.")
    try:
        internet_config = InternetConfig(args.relay_url, os.environ.get("RELAY_HOST_TOKEN", "")) if args.relay_url else None
    except ValueError as error:
        parser.error(str(error))
    try:
        address = private_address(args.address) if args.address else default_address()
    except (OSError, ValueError) as error:
        if args.address or not internet_config:
            parser.error(f"Could not select a Wi-Fi address. Use --address with your local IPv4 address. {error}")
        address = None
    try:
        root = tk.Tk()
    except tk.TclError:
        parser.exit(1, "Start Relay from a terminal in your Linux desktop session.\n")

    with tempfile.TemporaryDirectory(prefix="relay-") as directory:
        try:
            context, fingerprint = make_identity(address or "127.0.0.1", directory)
            pairing = Pairing()
            server = PairingServer(address, args.port, context, pairing) if address else None
        except (OSError, subprocess.SubprocessError) as error:
            parser.exit(1, f"Could not start the companion at {address}:{args.port}. {error}\n")
        with server if server else nullcontext():
            if server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                Desktop(root, pairing, f"{address}:{args.port}" if address else None, fingerprint, internet_config, context)
                root.mainloop()
            finally:
                pairing.disconnect()
                if server:
                    server.shutdown()


if __name__ == "__main__":
    main()
