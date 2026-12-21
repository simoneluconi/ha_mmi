/*
 * hamib: minimal DNS A-record client (UDP) and nameserver discovery.
 *
 * The static QNX libsocket resolver on the unit does not find a nameserver (there is no
 * /etc/resolv.conf; QNX keeps it in confstr(_CS_RESOLVE) = "nameserver_127.0.0.1", served by
 * dnsmasq). hamib therefore resolves by itself. Pure helpers here; the network loop is in net.c.
 */
#ifndef HAMIB_DNS_H
#define HAMIB_DNS_H

#include <stddef.h>
#include <netinet/in.h>

#define DNS_MAX_SERVERS 4

/* Parse nameservers from text. Accepts the QNX confstr format ("nameserver_1.2.3.4 domain_x",
 * '_' standing for a space inside an entry), resolv.conf lines ("nameserver 1.2.3.4") and plain
 * lists ("1.2.3.4, 5.6.7.8:5353"). Any IPv4[:port] token is taken. Returns the count. */
int dns_parse_servers(const char *text, struct sockaddr_in *out, int max);
/* System nameservers: confstr(_CS_RESOLVE) if available, else /etc/resolv.conf, else 127.0.0.1. */
int dns_system_servers(struct sockaddr_in *out, int max);
/* Look name up in a hosts file. 0 found, -1 not. */
int dns_hosts_lookup(const char *path, const char *name, struct in_addr *out);
/* Build a recursive A query. Returns length or -1. */
int dns_build_query(unsigned char *buf, size_t sz, unsigned id, const char *name);
/* Parse a response. Returns 0 with the first A record (CNAMEs followed implicitly),
 * 1 = valid answer without an A record (NXDOMAIN, NODATA, SERVFAIL), -1 = not our answer /
 * malformed (keep waiting). */
int dns_parse_answer(const unsigned char *buf, size_t n, unsigned id, struct in_addr *addr,
                     unsigned *ttl);

#endif
