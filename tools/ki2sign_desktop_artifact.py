"""Loopback bridge for integrated artifact bundles and an encrypted PC key."""
import contextlib
from pathlib import Path
import re
import sys
import tempfile

import ki2sign_desktop as desktop
import ki2artifact_signing as artifacts
import ki2sign_agent as agent


def prompt(value, digest):
    import tkinter as tk
    from tkinter import simpledialog

    targets = "\n".join(
        f"{item['name']}  {item['sha256']}\n" + "\n".join(
            f"{name}  {info['sha256']}" for name, info in item['inputs'].items())
        for item in value['targets'])
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        password = simpledialog.askstring(
            'KIKI OS 산출물 서명',
            f"{value['purpose']} · {value['release']}\n요청 {value['request_id']}\n"
            f"요청서 SHA-256 {digest}\n{targets}\n\n개인 키 암호",
            show='●', parent=root)
        if not password:
            raise InterruptedError()
        return password
    finally:
        root.destroy()


def sign(body, rid, digest, key, work, ask=prompt, der=agent.stable.OFFICIAL_DER):
    value, _, _ = artifacts.inspect_bundle(body, der, digest)
    agent.check(value['request_id'] == rid, 'Request ID mismatch')
    with tempfile.TemporaryDirectory(dir=work) as folder:
        path = Path(folder) / 'bundle.json'
        path.write_bytes(body)
        with contextlib.redirect_stdout(None):
            result = agent.artifact_agent(path, der, digest, key,
                                          confirm=lambda _: rid[-8:],
                                          prompt=lambda _: ask(value, digest))
        return result.read_bytes()


class Handler(desktop.Handler):
    def allowed(self):
        return super().allowed() and re.fullmatch(
            r'/sign/[a-f0-9]{32}/[a-f0-9]{64}', self.path) is not None


if __name__ == '__main__':
    key = Path(sys.argv[1]).resolve(strict=True)
    work = Path(__file__).resolve().parent
    desktop.PORT = 18765
    tempfile.tempdir = str(work)
    with desktop.Server((desktop.HOST, desktop.PORT), Handler) as server:
        server.signer = lambda body, rid, digest: sign(body, rid, digest, key, work)
        server.serve_forever()
