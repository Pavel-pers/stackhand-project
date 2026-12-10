/**
 * Canonical IPv4/IPv6 validator & normalizer aligned with backend U01 (`stackhand.app.servers.normalize_ip`).
 *
 * - IPv4: strictly 4 decimal octets 0..255 with NO leading zeros (e.g. rejects `01.2.3.4`, `999.1.1.1`).
 * - IPv6: RFC 5952 lowercase canonical compressed form, rejecting zone IDs (`%...`) and invalid syntax.
 */

const IPV4_STRICT_RE = /^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/;
const HEXTET_RE = /^[0-9a-fA-F]{1,4}$/;

function parseStrictIPv4(text: string): [number, number, number, number] | null {
  if (!IPV4_STRICT_RE.test(text)) {
    return null;
  }
  const parts = text.split(".");
  if (parts.length !== 4) {
    return null;
  }
  const nums: number[] = [];
  for (const part of parts) {
    const val = Number(part);
    if (!Number.isInteger(val) || val < 0 || val > 255) {
      return null;
    }
    nums.push(val);
  }
  return [nums[0]!, nums[1]!, nums[2]!, nums[3]!];
}

function parseIPv6Hextets(text: string): number[] | null {
  if (!text.includes(":")) {
    return null;
  }
  // Reject zone IDs, brackets, whitespace, or triple colons
  if (/[%\s[\]]/.test(text) || text.includes(":::")) {
    return null;
  }

  const doubleColonParts = text.split("::");
  if (doubleColonParts.length > 2) {
    return null;
  }

  const hasCompression = doubleColonParts.length === 2;
  const leftRaw = doubleColonParts[0] ?? "";
  const rightRaw = hasCompression ? (doubleColonParts[1] ?? "") : "";

  const expandSide = (side: string, allowEmbeddedIPv4: boolean): number[] | null => {
    if (side === "") {
      return [];
    }
    const tokens = side.split(":");
    const out: number[] = [];
    for (let idx = 0; idx < tokens.length; idx++) {
      const tok = tokens[idx]!;
      if (tok === "") {
        return null;
      }
      if (allowEmbeddedIPv4 && idx === tokens.length - 1 && tok.includes(".")) {
        const octets = parseStrictIPv4(tok);
        if (!octets) {
          return null;
        }
        out.push((octets[0] << 8) | octets[1], (octets[2] << 8) | octets[3]);
      } else {
        if (!HEXTEST_RE.test(tok)) {
          return null;
        }
        out.push(Number.parseInt(tok, 16));
      }
    }
    return out;
  };

  const left = expandSide(leftRaw, !hasCompression);
  if (!left) {
    return null;
  }
  const right = hasCompression ? expandSide(rightRaw, true) : [];
  if (!right) {
    return null;
  }

  const total = left.length + right.length;
  if (hasCompression) {
    if (total >= 8) {
      return null;
    }
    const zeros = new Array<number>(8 - total).fill(0);
    return [...left, ...zeros, ...right];
  }

  if (total !== 8) {
    return null;
  }
  return left;
}

const HEXTEST_RE = HEXTET_RE;

function formatCanonicalIPv6(hextets: number[]): string {
  // RFC 5952 §4.2: compress longest run of >= 2 consecutive zero hextets (leftmost wins ties).
  let bestStart = -1;
  let bestLen = 0;
  let curStart = -1;
  let curLen = 0;

  for (let i = 0; i < hextets.length; i++) {
    if (hextets[i] === 0) {
      if (curStart === -1) {
        curStart = i;
        curLen = 1;
      } else {
        curLen += 1;
      }
      if (curLen > bestLen) {
        bestStart = curStart;
        bestLen = curLen;
      }
    } else {
      curStart = -1;
      curLen = 0;
    }
  }

  if (bestLen < 2) {
    return hextets.map((h) => h.toString(16)).join(":");
  }

  const before = hextets.slice(0, bestStart).map((h) => h.toString(16)).join(":");
  const after = hextets
    .slice(bestStart + bestLen)
    .map((h) => h.toString(16))
    .join(":");
  return `${before}::${after}`;
}

/**
 * Validate and normalize an IPv4 or IPv6 address (after trimming surrounding whitespace).
 * Returns canonical compressed string or `null` if invalid.
 */
export function normalizeClientIp(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed || /\s/.test(trimmed) || trimmed.includes("%")) {
    return null;
  }

  const v4 = parseStrictIPv4(trimmed);
  if (v4) {
    return `${v4[0]}.${v4[1]}.${v4[2]}.${v4[3]}`;
  }

  const v6 = parseIPv6Hextets(trimmed);
  if (v6) {
    return formatCanonicalIPv6(v6);
  }

  return null;
}
