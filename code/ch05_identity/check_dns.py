"""Check that PaaS host names resolve to private IPs from where this runs.

Run it inside the VNet (for example with `az containerapp exec`) and from your
laptop. Inside, every host should be PRIVATE; outside, a host whose public
access is disabled will resolve PUBLIC but refuse connections.

Usage: python -m ch05_identity.check_dns aif-x.openai.azure.com staibookx.blob.core.windows.net
"""
import ipaddress
import socket
import sys


def resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    return sorted({i[4][0] for i in infos})


def classify(addresses: list[str]) -> str:
    if not addresses:
        return "UNRESOLVED"
    private = [ipaddress.ip_address(a).is_private for a in addresses]
    if all(private):
        return "PRIVATE"
    return "PUBLIC" if not any(private) else "MIXED"


def main(hosts: list[str]) -> int:
    worst = 0
    for h in hosts:
        try:
            addrs = resolve(h)
        except socket.gaierror as e:
            addrs, note = [], f" ({e})"
        else:
            note = ""
        verdict = classify(addrs)
        worst = max(worst, 0 if verdict == "PRIVATE" else 1)
        print(f"{verdict:<10} {h:<55} {', '.join(addrs)}{note}")
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
