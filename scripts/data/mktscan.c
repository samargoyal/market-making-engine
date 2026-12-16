/* mktscan: Stage 9 (docs/02). One pass over a Nasdaq TotalView-ITCH 5.0 stream
 * (stdin, already decompressed) that measures, for EVERY symbol, the market's
 * realized half-spread at 60 s: every execution booked from the resting side
 * at the pre-message touch and marked out against the mid 60 s later, exactly
 * as mm_engine.adverse_selection.market_spread_decomposition does on the
 * canonical frame built by mm_engine.lob from the itch-book LOBSTER export.
 *
 *   gcc -O2 -D__USE_MINGW_ANSI_STDIO=1 -o mktscan.exe scripts/data/mktscan.c   (outside data/)
 *   gzip -dc data/raw/itch/<day>/<file>.gz | mktscan.exe SYMBOLS.csv BLOCKS.csv
 *
 * What it replicates (per symbol, messages timestamped 09:30:00 <= t < 16:00:00,
 * the export's window; the book itself is kept from the start of the day):
 *   * rows: every message the export writes (A/F add, U replace = one event,
 *     X/D cancel, E/C execution, P hidden trade, Q cross, H/h halt) is one
 *     step, except the symbol's first message in the window, which only
 *     seeds the book (lob.step_boundaries);
 *   * a step's book is the state before its message; a step is kept when that
 *     touch is two-sided with ask > bid and the step is inside continuous
 *     trading: not at or before the opening cross's instant (the first cross
 *     in the window, if no execution came strictly earlier and the symbol is
 *     not halted), not inside a halt (from an H/h halt row to the resume row,
 *     and the resume's instant) (lob.outside_continuous_trading);
 *   * flows: an E/C execution against a bid is a provider purchase at the
 *     pre-step best bid, against an ask a provider sale at the best ask; an
 *     execution printing off the cent grid at $1 or more is left out; a P
 *     hidden trade is signed by the quote rule against the pre-step mid (at
 *     the mid: left out) (lob.classify_flows);
 *   * markout: the mid of the first KEPT step whose time is strictly after
 *     t + 60 s (schema.mid_asof); none before the window ends = left out.
 * Two variants: ENGINE = visible + signed hidden executions (the engine's
 * market measure, used only for the validation gate); DISPLAYED = visible
 * executions only (the Stage 9 selection measure).
 * Known approximations, both rare: a halt resume's instant is outside only
 * from the resume row on (the engine also drops earlier rows of that instant),
 * and a halted-before-09:30 symbol counts as trading until its first halt row
 * in the window (the engine does the same: it only sees rows in the window).
 *
 * Eligibility counts (09:30-16:00, every message): displayed executions = E,
 * and C with Printable = 'Y'; their unweighted mean price.
 *
 * SYMBOLS.csv: locate,symbol,authenticity,etp,n_displayed_rth,mean_price,
 *   then per variant (eng_, disp_): n,volume,sum_v_eff_usd,sum_v_real_usd,sum_v_real_bps
 * BLOCKS.csv: symbol,variant,block,n,volume,sum_v_real_usd,sum_v_real_bps
 *   (block = 5-minute block of 09:30-16:00 holding the execution, 0..77)
 */
#include <fcntl.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NLOC 65536
#define HBITS 23
#define HSIZE (1u << HBITS)
#define HMASK (HSIZE - 1u)
#define LO_NS 34200000000000ULL /* 09:30:00 */
#define HI_NS 57600000000000ULL /* 16:00:00 */
#define HORIZON_NS 60000000000ULL
#define BLOCK_NS 300000000000ULL
#define NBLOCK 78
#define NVAR 2 /* 0 engine, 1 displayed */
#define PRICE_SCALE 10000u
#define CENT 100u

typedef struct {
    uint64_t key; /* order ref + 1; 0 = empty */
    uint32_t price;
    uint32_t shares;
    uint16_t loc;
    int8_t side; /* +1 bid, -1 ask */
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

static uint64_t dup_ref, unknown_ref;

static Entry *insert(uint64_t ref, uint32_t price, uint32_t shares, uint16_t loc, int8_t side) {
    uint64_t key = ref + 1;
    uint32_t i = slot_of(key);
    while (table[i].key) {
        if (table[i].key == key) { dup_ref++; return NULL; }
        i = (i + 1) & HMASK;
    }
    table[i].key = key;
    table[i].price = price;
    table[i].shares = shares;
    table[i].loc = loc;
    table[i].side = side;
    if (++live > peak) peak = live;
    if (live > (HSIZE / 4) * 3) {
        fprintf(stderr, "FATAL: order table over 75%% full (%u live orders)\n", live);
        exit(3);
    }
    return &table[i];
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

/* ---- price levels: per symbol and side, sorted by key ascending, best LAST.
 * key = price for bids, UINT32_MAX - price for asks. */
typedef struct {
    uint32_t *key;
    uint64_t *size;
    int n, cap;
} Side;

static Side book[NLOC][2]; /* [0] bids, [1] asks */

static uint32_t side_key(int8_t side, uint32_t price) { return side > 0 ? price : UINT32_MAX - price; }

static int lower_bound(const Side *s, uint32_t k) {
    int lo = 0, hi = s->n;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (s->key[mid] < k) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

static void level_add(uint16_t loc, int8_t side, uint32_t price, uint64_t shares) {
    if (!shares) return;
    Side *s = &book[loc][side > 0 ? 0 : 1];
    uint32_t k = side_key(side, price);
    int i = lower_bound(s, k);
    if (i < s->n && s->key[i] == k) { s->size[i] += shares; return; }
    if (s->n == s->cap) {
        s->cap = s->cap ? 2 * s->cap : 64;
        s->key = (uint32_t *)realloc(s->key, (size_t)s->cap * sizeof(uint32_t));
        s->size = (uint64_t *)realloc(s->size, (size_t)s->cap * sizeof(uint64_t));
        if (!s->key || !s->size) { fprintf(stderr, "FATAL: out of memory (levels)\n"); exit(2); }
    }
    memmove(s->key + i + 1, s->key + i, (size_t)(s->n - i) * sizeof(uint32_t));
    memmove(s->size + i + 1, s->size + i, (size_t)(s->n - i) * sizeof(uint64_t));
    s->key[i] = k;
    s->size[i] = shares;
    s->n++;
}

static uint64_t level_missing;

static void level_remove(uint16_t loc, int8_t side, uint32_t price, uint64_t shares) {
    if (!shares) return;
    Side *s = &book[loc][side > 0 ? 0 : 1];
    uint32_t k = side_key(side, price);
    int i = lower_bound(s, k);
    if (i >= s->n || s->key[i] != k) { level_missing++; return; }
    if (s->size[i] > shares) { s->size[i] -= shares; return; }
    if (s->size[i] < shares) level_missing++;
    memmove(s->key + i, s->key + i + 1, (size_t)(s->n - i - 1) * sizeof(uint32_t));
    memmove(s->size + i, s->size + i + 1, (size_t)(s->n - i - 1) * sizeof(uint64_t));
    s->n--;
}

/* best prices; 0 = side empty */
static uint32_t best_bid(uint16_t loc) {
    const Side *s = &book[loc][0];
    return s->n ? s->key[s->n - 1] : 0;
}
static uint32_t best_ask(uint16_t loc) {
    const Side *s = &book[loc][1];
    return s->n ? UINT32_MAX - s->key[s->n - 1] : 0;
}

/* ---- per-symbol frame state */
static char name[NLOC][9];
static char authenticity[NLOC], etp[NLOC], in_directory[NLOC];
static uint8_t seeded[NLOC];
static uint8_t halted[NLOC];
static uint64_t resume_ts[NLOC]; /* 0 = none */
static uint8_t open_state[NLOC]; /* 0 no cross yet, 1 trimmed, 2 not trimmed */
static uint64_t open_cutoff[NLOC];
static uint64_t first_exec_ts[NLOC]; /* 0 = none yet (in the window) */
static uint64_t n_disp_rth[NLOC], disp_price_sum[NLOC];

typedef struct {
    uint64_t due;     /* t + 60 s */
    uint64_t ts;      /* execution time */
    uint32_t touch;   /* provider price (pre-step touch of its side) */
    uint64_t twice_mid0;
    uint32_t volume;
    int8_t side;      /* provider: +1 bought (at the bid), -1 sold (at the ask) */
    uint8_t variants; /* bit 0 engine, bit 1 displayed */
    uint8_t block;
} Pending;

typedef struct {
    Pending *q;
    int head, n, cap;
} Queue;

static Queue pend[NLOC];

typedef struct {
    double n, vol, eff_usd, real_usd, real_bps;
} Acc;

static Acc *acc[NLOC]; /* [NVAR][NBLOCK], allocated on first use */
static uint64_t pending_unresolved, pending_discarded;

static void push(uint16_t loc, const Pending *p) {
    Queue *qu = &pend[loc];
    if (qu->head > 0 && qu->head + qu->n == qu->cap) { /* compact */
        memmove(qu->q, qu->q + qu->head, (size_t)qu->n * sizeof(Pending));
        qu->head = 0;
    }
    if (qu->head + qu->n == qu->cap) {
        qu->cap = qu->cap ? 2 * qu->cap : 64;
        qu->q = (Pending *)realloc(qu->q, (size_t)qu->cap * sizeof(Pending));
        if (!qu->q) { fprintf(stderr, "FATAL: out of memory (pending)\n"); exit(2); }
    }
    qu->q[qu->head + qu->n] = *p;
    qu->n++;
}

static void book_result(uint16_t loc, const Pending *p, uint64_t twice_mid_later) {
    if (!acc[loc]) {
        acc[loc] = (Acc *)calloc(NVAR * NBLOCK, sizeof(Acc));
        if (!acc[loc]) { fprintf(stderr, "FATAL: out of memory (acc)\n"); exit(2); }
    }
    /* effective and realized half-spreads in USD (prices are USD * 1e4) */
    double mid0 = (double)p->twice_mid0 / 2.0, later = (double)twice_mid_later / 2.0, touch = (double)p->touch;
    double eff = p->side > 0 ? mid0 - touch : touch - mid0;
    double real = p->side > 0 ? later - touch : touch - later;
    eff /= PRICE_SCALE;
    real /= PRICE_SCALE;
    double bps = real / (mid0 / PRICE_SCALE) * 1e4;
    double v = (double)p->volume;
    for (int var = 0; var < NVAR; var++) {
        if (!(p->variants & (1u << var))) continue;
        Acc *a = &acc[loc][var * NBLOCK + p->block];
        a->n += 1.0;
        a->vol += v;
        a->eff_usd += v * eff;
        a->real_usd += v * real;
        a->real_bps += v * bps;
    }
}

/* resolve every pending execution due strictly before this kept step's time */
static void resolve(uint16_t loc, uint64_t ts, uint64_t twice_mid_now) {
    Queue *qu = &pend[loc];
    while (qu->n && qu->q[qu->head].due < ts) {
        book_result(loc, &qu->q[qu->head], twice_mid_now);
        qu->head++;
        qu->n--;
    }
    if (!qu->n) qu->head = 0;
}

static uint8_t block_of(uint64_t ts) {
    uint64_t b = (ts - LO_NS) / BLOCK_NS;
    return (uint8_t)(b >= NBLOCK ? NBLOCK - 1 : b);
}

static uint64_t count_type[256], bad_len, n_dir;

static const int expected_len[256] = {
    ['S'] = 12, ['R'] = 39, ['H'] = 25, ['h'] = 21, ['A'] = 36, ['F'] = 40, ['E'] = 31,
    ['C'] = 36, ['X'] = 23, ['D'] = 19, ['U'] = 35, ['P'] = 44, ['Q'] = 40, ['B'] = 19,
};

/* Called for each exported message in the window, BEFORE it changes the
 * book. exec_side/exec_price describe an E/C execution (0 = none); hidden_px
 * a P trade (0 = none). Returns nothing; queues the step's flows. */
static void step(uint16_t loc, uint64_t ts, unsigned char type, int8_t exec_side, uint32_t exec_price,
                 uint32_t exec_shares, uint32_t hidden_px, uint32_t hidden_shares) {
    if (!seeded[loc]) { /* message 0 only initialises the book */
        seeded[loc] = 1;
        return;
    }
    int outside = halted[loc] || (resume_ts[loc] && ts == resume_ts[loc]) ||
                  (open_state[loc] == 1 && ts <= open_cutoff[loc]);
    uint32_t bb = best_bid(loc), ba = best_ask(loc);
    int valid = bb && ba && ba > bb;
    if (outside || !valid) return;
    uint64_t twice_mid = (uint64_t)bb + ba;
    resolve(loc, ts, twice_mid);
    Pending p;
    p.due = ts + HORIZON_NS;
    p.ts = ts;
    p.twice_mid0 = twice_mid;
    p.block = block_of(ts);
    if (exec_side && (type == 'E' || type == 'C')) {
        int off_grid = exec_price >= PRICE_SCALE && exec_price % CENT != 0;
        if (off_grid || !exec_shares) return;
        p.side = exec_side; /* resting side: a bid executed = provider bought */
        p.touch = exec_side > 0 ? bb : ba;
        p.volume = exec_shares;
        p.variants = 3;
        push(loc, &p);
    } else if (type == 'P' && hidden_shares) {
        uint64_t twice_px = 2ull * hidden_px;
        if (twice_px == twice_mid) return; /* unsigned at the mid */
        int buy_mo = twice_px > twice_mid;
        p.side = buy_mo ? -1 : 1;
        p.touch = buy_mo ? ba : bb;
        p.volume = hidden_shares;
        p.variants = 1;
        push(loc, &p);
    }
    (void)type;
}

static void halt_row(uint16_t loc, uint64_t ts, int price) {
    halted[loc] = price != 1;
    if (price == 1) resume_ts[loc] = ts;
}

static void handle(const unsigned char *m, uint32_t len) {
    unsigned char type = m[0];
    count_type[type]++;
    if (expected_len[type] && (int)len != expected_len[type]) { bad_len++; return; }
    uint16_t loc = (uint16_t)be16(m + 1);
    uint64_t ts = be48(m + 5);
    int win = ts >= LO_NS && ts < HI_NS;
    Entry *e;
    switch (type) {
    case 'R':
        memcpy(name[loc], m + 11, 8);
        name[loc][8] = 0;
        for (int k = 7; k >= 0 && name[loc][k] == ' '; k--) name[loc][k] = 0;
        authenticity[loc] = (char)m[29];
        etp[loc] = (char)m[33];
        if (!in_directory[loc]) n_dir++;
        in_directory[loc] = 1;
        break;
    case 'A':
    case 'F': {
        int8_t side = m[19] == 'B' ? 1 : -1;
        uint32_t shares = be32(m + 20), price = be32(m + 32);
        if (!shares) break;
        if (win) step(loc, ts, type, 0, 0, 0, 0, 0);
        if (insert(be64(m + 11), price, shares, loc, side)) level_add(loc, side, price, shares);
        break;
    }
    case 'U': {
        e = find(be64(m + 11));
        if (!e) { unknown_ref++; break; } /* the export writes no row without the old order */
        if (win) step(loc, ts, type, 0, 0, 0, 0, 0);
        int8_t side = e->side;
        uint16_t l = e->loc;
        level_remove(l, side, e->price, e->shares);
        erase(e);
        uint32_t shares = be32(m + 27), price = be32(m + 31);
        if (shares && insert(be64(m + 19), price, shares, l, side)) level_add(l, side, price, shares);
        break;
    }
    case 'X':
    case 'D': {
        e = find(be64(m + 11));
        if (!e) { unknown_ref++; break; }
        if (win) step(loc, ts, type, 0, 0, 0, 0, 0);
        uint32_t c = type == 'D' ? e->shares : be32(m + 19);
        if (c >= e->shares) { level_remove(e->loc, e->side, e->price, e->shares); erase(e); }
        else { level_remove(e->loc, e->side, e->price, c); e->shares -= c; }
        break;
    }
    case 'E':
    case 'C': {
        uint32_t shares = be32(m + 19);
        e = find(be64(m + 11));
        if (!e) { unknown_ref++; break; }
        uint32_t price = type == 'C' ? be32(m + 32) : e->price;
        if (win && (type == 'E' || m[31] == 'Y')) {
            n_disp_rth[loc]++;
            disp_price_sum[loc] += price;
        }
        if (win) {
            if (open_state[loc] == 0 && !first_exec_ts[loc]) first_exec_ts[loc] = ts;
            step(loc, ts, type, e->side, price, shares, 0, 0);
        }
        uint32_t c = shares >= e->shares ? e->shares : shares;
        level_remove(e->loc, e->side, e->price, c);
        if (shares >= e->shares) erase(e);
        else e->shares -= shares;
        break;
    }
    case 'P':
        if (win) {
            if (open_state[loc] == 0 && !first_exec_ts[loc]) first_exec_ts[loc] = ts;
            step(loc, ts, type, 0, 0, 0, be32(m + 32), be32(m + 20));
        }
        break;
    case 'Q':
        if (win) {
            if (open_state[loc] == 0) { /* the first cross in the window (decided before its own row) */
                int halted_here = halted[loc] || (resume_ts[loc] && ts == resume_ts[loc]);
                int executed_before = first_exec_ts[loc] && first_exec_ts[loc] < ts;
                if (!halted_here && !executed_before) {
                    open_state[loc] = 1;
                    open_cutoff[loc] = ts;
                    /* executions at the cross's own instant, already queued, are outside */
                    Queue *qu = &pend[loc];
                    while (qu->n && qu->q[qu->head].ts <= ts) { qu->head++; qu->n--; pending_discarded++; }
                } else {
                    open_state[loc] = 2;
                }
            }
            step(loc, ts, type, 0, 0, 0, 0, 0);
        }
        break;
    case 'H':
        if (win) {
            unsigned char st = m[19];
            int price = (st == 'H' || st == 'P') ? -1 : (st == 'Q' ? 0 : (st == 'T' ? 1 : -1));
            halt_row(loc, ts, price); /* the row's own state counts for itself */
            step(loc, ts, type, 0, 0, 0, 0, 0);
        }
        break;
    case 'h':
        if (win) {
            halt_row(loc, ts, m[20] == 'H' ? -1 : 1);
            step(loc, ts, type, 0, 0, 0, 0, 0);
        }
        break;
    default:
        break;
    }
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: mktscan SYMBOLS.csv BLOCKS.csv < itch_stream\n");
        return 1;
    }
    _setmode(_fileno(stdin), _O_BINARY);
    table = (Entry *)calloc(HSIZE, sizeof(Entry));
    if (!table) { fprintf(stderr, "FATAL: cannot allocate the order table\n"); return 2; }
    size_t cap = 1u << 24, have = 0, pos = 0;
    unsigned char *buf = (unsigned char *)malloc(cap);
    uint64_t n_msgs = 0, n_bytes = 0;
    for (;;) {
        if (pos > 0) {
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
    for (uint32_t loc = 0; loc < NLOC; loc++) pending_unresolved += (uint64_t)pend[loc].n;

    FILE *fs = fopen(argv[1], "w"), *fb = fopen(argv[2], "w");
    if (!fs || !fb) { fprintf(stderr, "FATAL: cannot open the output files\n"); return 2; }
    fprintf(fs, "locate,symbol,authenticity,etp,n_displayed_rth,mean_price");
    const char *var_name[NVAR] = {"eng", "disp"};
    for (int v = 0; v < NVAR; v++)
        fprintf(fs, ",%s_n,%s_volume,%s_sum_v_eff_usd,%s_sum_v_real_usd,%s_sum_v_real_bps", var_name[v],
                var_name[v], var_name[v], var_name[v], var_name[v]);
    fprintf(fs, "\n");
    fprintf(fb, "symbol,variant,block,n,volume,sum_v_real_usd,sum_v_real_bps\n");
    for (uint32_t loc = 0; loc < NLOC; loc++) {
        if (!in_directory[loc] && !n_disp_rth[loc] && !acc[loc]) continue;
        double mean = n_disp_rth[loc] ? (double)disp_price_sum[loc] / (double)n_disp_rth[loc] / PRICE_SCALE : 0.0;
        fprintf(fs, "%u,%s,%c,%c,%llu,%.6f", loc, name[loc], authenticity[loc] ? authenticity[loc] : '?',
                etp[loc] ? etp[loc] : '?', (unsigned long long)n_disp_rth[loc], mean);
        for (int v = 0; v < NVAR; v++) {
            Acc t = {0, 0, 0, 0, 0};
            if (acc[loc])
                for (int b = 0; b < NBLOCK; b++) {
                    const Acc *a = &acc[loc][v * NBLOCK + b];
                    t.n += a->n; t.vol += a->vol; t.eff_usd += a->eff_usd;
                    t.real_usd += a->real_usd; t.real_bps += a->real_bps;
                    if (a->n > 0)
                        fprintf(fb, "%s,%s,%d,%.0f,%.0f,%.17g,%.17g\n", name[loc], var_name[v], b, a->n, a->vol,
                                a->real_usd, a->real_bps);
                }
            fprintf(fs, ",%.0f,%.0f,%.17g,%.17g,%.17g", t.n, t.vol, t.eff_usd, t.real_usd, t.real_bps);
        }
        fprintf(fs, "\n");
    }
    fclose(fs);
    fclose(fb);
    fprintf(stderr, "bytes %llu messages %llu directory %llu\n", (unsigned long long)n_bytes,
            (unsigned long long)n_msgs, (unsigned long long)n_dir);
    fprintf(stderr, "types:");
    for (int c = 'A'; c <= 'z'; c++)
        if (count_type[c]) fprintf(stderr, " %c=%llu", c, (unsigned long long)count_type[c]);
    fprintf(stderr, "\nunknown refs %llu, duplicate refs %llu, bad lengths %llu, level mismatches %llu, "
                    "peak live orders %u, live at end %u, pending unresolved %llu, discarded at the open %llu\n",
            (unsigned long long)unknown_ref, (unsigned long long)dup_ref, (unsigned long long)bad_len,
            (unsigned long long)level_missing, peak, live, (unsigned long long)pending_unresolved,
            (unsigned long long)pending_discarded);
    return 0;
}
