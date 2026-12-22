"""What counts as a house-network address, for the api's direct calls to LAN devices
(the JStream studio, the owner's cameras). Those calls skip the web tools' netguard on
purpose — it exists to keep the box OFF private addresses — so this is their guard."""

import ipaddress


def lan_address(host: str) -> bool:
    """Whether `host` is an address a device on the house network could have: a private
    or link-local IP literal, never loopback, unspecified or one of the box's own Docker
    networks. A forged mDNS answer (JStream) or a typed camera address could otherwise
    point the api's connection at a service inside the box."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        # `::ffff:172.18.0.2` reaches what `172.18.0.2` does, so it is judged as that.
        address = address.ipv4_mapped
    if address in _THIS_NETWORK:
        return False
    if address.is_loopback or address.is_unspecified or address.is_multicast:
        return False
    if any(address in net for net in _DOCKER_POOLS):
        return False
    if address in _METADATA_ADDRESSES:
        return False
    return address.is_private or address.is_link_local


_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")
# Docker's default bridge pools on the box (172.17-31.x.x): the api's own neighbors (db,
# the model servers) live there, and a house network almost never does.
_DOCKER_POOLS = tuple(ipaddress.ip_network(f"172.{second}.0.0/16") for second in range(17, 32))
# Cloud-metadata endpoints share the link-local block but hand out credentials, so they
# are refused even though the box runs on-prem and a house device never carries them.
_METADATA_ADDRESSES = frozenset(
    ipaddress.ip_address(h) for h in ("169.254.169.254", "fd00:ec2::254")
)
