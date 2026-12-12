/* itchscan: one pass over a Nasdaq TotalView-ITCH 5.0 stream (stdin, already
 * decompressed). How the Phase 3 stock lists were chosen (by rth_trades):
 *   gcc -O2 -o itchscan.exe scripts/data/itchscan.c   (outside data/)
 *   gzip -dc data/raw/itch/<day>/<file>.gz | itchscan.exe > outputs/nasdaq_symbols_<date>_rows.csv
 * Writes nothing but a per-symbol CSV of trade counts to stdout
 * and a summary to stderr. No conversion of the feed.
 *
 * Trades counted (one per message, i.e. one per print):
 *   E  order executed            price = the order's price (from its add / replace)
 *   C  order executed with price  only Printable == 'Y' (spec: 'N' prints are
 *                                 reported in the cross and must not be counted)
 *   P  non-cross trade           hidden / non-displayed executions
 *   Q  cross trade               opening / closing / halt / IPO crosses, shares > 0
 * B (broken trade) messages are counted but not subtracted.
 *
 * Live orders are tracked in an open-addressing hash (order ref -> price,
 * shares) so E executions get a price; A/F add, U replace, X cancel, D delete,
 * E/C executions maintain it.
 */
#include <fcntl.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NLOC 65536
#define HBITS 25
#define HSIZE (1u << HBITS)
#define HMASK (HSIZE - 1u)
#define RTH_START 34200000000000ULL /* 09:30:00 in ns after midnight */
#define RTH_END 57600000000000ULL   /* 16:00:00 */

typedef struct {
    uint64_t key; /* order ref + 1; 0 = empty slot */
    uint32_t price;
    uint32_t shares;
} Entry;

static Entry *table;
static uint32_t live, peak;

static uint32_t be16(const unsigned char *p) { return ((uint32_t)p[0] << 8) | p[1]; }
static uint32_t be32(const unsigned char *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static uint64_t be48(const unsigned char *p) { return ((uint64_t)be16(p) << 32) | be32(p + 2); }
static uint64_t be64(const unsigned char *p) { return ((uint64_t)be32(p) << 32) | be32(p + 4); }

static uint32_t slot_of(uint64_t k) {
    k ^= k >> 33;
    k *= 0xff51afd7ed558ccdULL;
    k ^= k >> 33;
    k *= 0xc4ceb9fe1a85ec53ULL;
    k ^= k >> 33;
    return (uint32_t)k & HMASK;
}

static Entry *find(uint64_t ref) {
    uint64_t key = ref + 1;
    uint32_t i = slot_of(key);
    while (table[i].key) {
        if (table[i].key == key) return &table[i];
        i = (i + 1) & HMASK;
    }
    return NULL;
}

static int insert(uint64_t ref, uint32_t price, uint32_t shares) {
    uint64_t key = ref + 1;
    uint32_t i = slot_of(key);
    while (table[i].key) {
        if (table[i].key == key) return 0; /* duplicate ref */
        i = (i + 1) & HMASK;
    }
    table[i].key = key;
    table[i].price = price;
    table[i].shares = shares;
    if (++live > peak) peak = live;
    if (live > (HSIZE / 4) * 3) {
        fprintf(stderr, "FATAL: hash table over 75%% full (%u live orders)\n", live);
        exit(3);
    }
    return 1;
}

static void erase(Entry *e) { /* linear probing, backward-shift deletion */
    uint32_t i = (uint32_t)(e - table), j = i;
    for (;;) {
        j = (j + 1) & HMASK;
        if (!table[j].key) break;
        uint32_t k = slot_of(table[j].key);
        int stays = (i <= j) ? (i < k && k <= j) : (k > i || k <= j);
        if (!stays) {
            table[i] = table[j];
            i = j;
        }
    }
    table[i].key = 0;
    live--;
}

/* per stock locate */
static char name[NLOC][9];
static char category[NLOC], etp[NLOC], in_directory[NLOC];
static uint64_t trades[NLOC], rth_trades[NLOC], volume[NLOC], notional[NLOC], price_sum[NLOC];
static uint64_t priced_trades[NLOC];
static uint64_t n_e[NLOC], n_c[NLOC], n_p[NLOC], n_q[NLOC], n_b[NLOC];
static uint64_t rth_type[NLOC][5]; /* E, C printable, C non-printable, P, Q */
#define RTH(ts) ((ts) >= RTH_START && (ts) < RTH_END)
static uint64_t rth_rows[NLOC]; /* LOBSTER-format rows 09:30-16:00: one per order message, two per replace */
static uint64_t day_rows[NLOC]; /* the same count over the whole day */

static uint64_t count_type[256], c_nonprintable, unknown_ref, dup_ref, bad_len, n_dir;

static void trade(uint32_t loc, uint64_t ts, uint64_t shares, uint32_t price, int priced) {
    trades[loc]++;
    if (ts >= RTH_START && ts < RTH_END) rth_trades[loc]++;
    if (priced) {
        priced_trades[loc]++;
        volume[loc] += shares;
        notional[loc] += shares * (uint64_t)price;
        price_sum[loc] += price;
    }
}

static const int expected_len[256] = {
    ['S'] = 12, ['R'] = 39, ['A'] = 36, ['F'] = 40, ['E'] = 31, ['C'] = 36, ['X'] = 23,
    ['D'] = 19, ['U'] = 35, ['P'] = 44, ['Q'] = 40, ['B'] = 19,
};

static void handle(const unsigned char *m, uint32_t len) {
    unsigned char type = m[0];
    count_type[type]++;
    if (expected_len[type] && (int)len != expected_len[type]) {
        bad_len++;
        return;
    }
    uint32_t loc = be16(m + 1);
    uint64_t ts = be48(m + 5);
    Entry *e;
    {
        uint64_t r = 0;
        switch (type) {
        case 'A': case 'F': case 'X': case 'D': case 'E': case 'C': case 'P': case 'Q':
            r = 1;
            break;
        case 'U':
            r = 2;
            break;
        default:
            break;
        }
        day_rows[loc] += r;
        if (RTH(ts)) rth_rows[loc] += r;
    }
    switch (type) {
    case 'R':
        memcpy(name[loc], m + 11, 8);
        name[loc][8] = 0;
        for (int k = 7; k >= 0 && name[loc][k] == ' '; k--) name[loc][k] = 0;
        category[loc] = (char)m[19];
        etp[loc] = (char)m[33];
        if (!in_directory[loc]) n_dir++;
        in_directory[loc] = 1;
        break;
    case 'A':
    case 'F':
        if (!insert(be64(m + 11), be32(m + 32), be32(m + 20))) dup_ref++;
        break;
    case 'U':
        e = find(be64(m + 11));
        if (e) erase(e);
        else unknown_ref++;
        if (!insert(be64(m + 19), be32(m + 31), be32(m + 27))) dup_ref++;
        break;
    case 'X':
        e = find(be64(m + 11));
        if (!e) { unknown_ref++; break; }
        {
            uint32_t c = be32(m + 19);
            if (c >= e->shares) erase(e);
            else e->shares -= c;
        }
        break;
    case 'D':
        e = find(be64(m + 11));
        if (e) erase(e);
        else unknown_ref++;
        break;
    case 'E':
    case 'C': {
        uint32_t shares = be32(m + 19);
        e = find(be64(m + 11));
        uint32_t price = 0;
        int priced = 0;
        if (type == 'C') {
            price = be32(m + 32);
            priced = 1;
        } else if (e) {
            price = e->price;
            priced = 1;
        }
        if (!e) unknown_ref++;
        if (type == 'E') n_e[loc]++;
        if (RTH(ts)) rth_type[loc][type == 'E' ? 0 : (m[31] == 'Y' ? 1 : 2)]++;
        if (type == 'C' && m[31] != 'Y') c_nonprintable++;
        else {
            if (type == 'C') n_c[loc]++;
            trade(loc, ts, shares, price, priced);
        }
        if (e) {
            if (shares >= e->shares) erase(e);
            else e->shares -= shares;
        }
        break;
    }
    case 'P':
        n_p[loc]++;
        if (RTH(ts)) rth_type[loc][3]++;
        trade(loc, ts, be32(m + 20), be32(m + 32), 1);
        break;
    case 'Q': {
        uint64_t shares = be64(m + 11);
        if (shares > 0) {
            n_q[loc]++;
            if (RTH(ts)) rth_type[loc][4]++;
            trade(loc, ts, shares, be32(m + 27), 1);
        }
        break;
    }
    case 'B':
        n_b[loc]++;
        break;
    default:
        break;
    }
}

int main(void) {
    _setmode(_fileno(stdin), _O_BINARY);
    table = (Entry *)calloc(HSIZE, sizeof(Entry));
    if (!table) {
        fprintf(stderr, "FATAL: cannot allocate the order table\n");
        return 2;
    }
    size_t cap = 1u << 24, have = 0, pos = 0;
    unsigned char *buf = (unsigned char *)malloc(cap);
    uint64_t n_msgs = 0, n_bytes = 0;
    for (;;) {
        if (pos > 0) { /* keep the unparsed tail at the front */
            memmove(buf, buf + pos, have - pos);
            have -= pos;
            pos = 0;
        }
        size_t got = fread(buf + have, 1, cap - have, stdin);
        n_bytes += got;
        have += got;
        while (have - pos >= 2) {
            uint32_t len = be16(buf + pos);
            if (have - pos < 2 + (size_t)len) break;
            handle(buf + pos + 2, len);
            n_msgs++;
            pos += 2 + len;
        }
        if (got == 0) break;
    }
    if (have - pos != 0) fprintf(stderr, "WARNING: %u trailing bytes not a whole message\n", (unsigned)(have - pos));

    printf("locate,symbol,market_category,etp,trades,rth_trades,priced_trades,volume,vwap,mean_price,n_E,n_C,n_P,n_Q,n_B,rth_E,rth_C,rth_C_nonprintable,rth_P,rth_Q,rth_rows,day_rows\n");
    for (uint32_t loc = 0; loc < NLOC; loc++) {
        if (!in_directory[loc] && !trades[loc]) continue;
        double vwap = volume[loc] ? (double)notional[loc] / (double)volume[loc] / 1e4 : 0.0;
        double mean = priced_trades[loc] ? (double)price_sum[loc] / (double)priced_trades[loc] / 1e4 : 0.0;
        printf("%u,%s,%c,%c,%llu,%llu,%llu,%llu,%.6f,%.6f,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu\n", loc, name[loc],
               category[loc] ? category[loc] : '?', etp[loc] ? etp[loc] : '?',
               (unsigned long long)trades[loc], (unsigned long long)rth_trades[loc],
               (unsigned long long)priced_trades[loc], (unsigned long long)volume[loc], vwap, mean,
               (unsigned long long)n_e[loc], (unsigned long long)n_c[loc], (unsigned long long)n_p[loc],
               (unsigned long long)n_q[loc], (unsigned long long)n_b[loc],
               (unsigned long long)rth_type[loc][0], (unsigned long long)rth_type[loc][1],
               (unsigned long long)rth_type[loc][2], (unsigned long long)rth_type[loc][3],
               (unsigned long long)rth_type[loc][4], (unsigned long long)rth_rows[loc],
               (unsigned long long)day_rows[loc]);
    }
    fprintf(stderr, "bytes %llu messages %llu directory %llu\n", (unsigned long long)n_bytes,
            (unsigned long long)n_msgs, (unsigned long long)n_dir);
    fprintf(stderr, "types:");
    for (int c = 'A'; c <= 'Z'; c++)
        if (count_type[c]) fprintf(stderr, " %c=%llu", c, (unsigned long long)count_type[c]);
    fprintf(stderr, "\nC non-printable %llu, unknown refs %llu, duplicate refs %llu, bad lengths %llu, "
                    "peak live orders %u, live at end %u\n",
            (unsigned long long)c_nonprintable, (unsigned long long)unknown_ref,
            (unsigned long long)dup_ref, (unsigned long long)bad_len, peak, live);
    return 0;
}
