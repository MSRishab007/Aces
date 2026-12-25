"""Sends emails.

For now they only appear in the terminal. Before anyone outside the team uses Aces,
`send` must use a real email service, because codes must never appear in server logs.
"""


def send(to: str, subject: str, body: str) -> None:
    print(f"\n----- Email to {to} -----\n{subject}\n\n{body}\n-----\n", flush=True)
