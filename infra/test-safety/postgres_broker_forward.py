"""Single-port TCP forwarding for the isolated PostgreSQL Runtime network."""
import argparse
import ipaddress
import select
import socket
import time

PORT = 54947
def relay(first, second):
    deadline = time.monotonic() + 10
    readers = {first: second, second: first}
    while readers:
        ready, _, _ = select.select(tuple(readers), (), (), max(0, deadline - time.monotonic()))
        if not ready:
            return
        for source in ready:
            target = readers[source]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            source.settimeout(remaining)
            data = source.recv(16384)
            if data:
                target.settimeout(max(0.001, deadline - time.monotonic()))
                target.sendall(data)
            else:
                del readers[source]
                target.shutdown(socket.SHUT_WR)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('listen_ip', type=ipaddress.IPv4Address)
    parser.add_argument('host_ip', type=ipaddress.IPv4Address,
                        help='Docker Desktop host address verified from the uplink')
    args = parser.parse_args()
    for ip in (args.listen_ip, args.host_ip):
        if not ip.is_private or ip.is_unspecified or ip.is_loopback:
            parser.error('specific private interface and host addresses are required')
    if args.listen_ip == args.host_ip:
        parser.error('the upstream host cannot equal the listener')
    with socket.create_server((str(args.listen_ip), PORT)) as server:
        while True:
            client, _ = server.accept()
            with client:
                try:
                    with socket.create_connection((str(args.host_ip), PORT), timeout=3) as upstream:
                        relay(client, upstream)
                except OSError:
                    continue


if __name__ == '__main__':
    main()
