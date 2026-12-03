import type {
  TrendCategoryCode,
  TrendLatestSource,
  TrendListItem,
} from "../types/trend";

// Exact stored observation URLs, not arbitrary URLs from the same host.
// Mirror the six frozen Explore root cats; leave source_url untouched.
const EXPLORE_CATEGORIES = new Map<string, number>(
  [5, 41, 3, 71, 68, 44].map((cat) => [
    `https://trends.google.com/trends/explore?date=now%207-d&geo=KR&cat=${cat}&hl=ko`,
    cat,
  ] as const),
);

export function getExploreCategory(source: TrendLatestSource | null): number | null {
  return source?.platform === "ETC"
    ? EXPLORE_CATEGORIES.get(source.source_url) ?? null
    : null;
}

// A new browser search from the original title, never the observed Topic ID.
// Google Trends may interpret commas, quotes, + and leading - as syntax.
export function getExploreInterestUrl(
  source: TrendLatestSource | null,
  topic?: string,
): string | null {
  const cat = getExploreCategory(source);
  const term = topic?.trim();
  if (cat === null || !term || term.length > 255 ||
      /[,+"\u0000-\u001f\u007f]/.test(term) ||
      /(?:^|\s)-/.test(term) || /^\/[mg]\//.test(term)) {
    return null;
  }
  try {
    return `https://trends.google.com/explore?date=now%207-d&geo=KR&cat=${cat}&hl=ko&q=${encodeURIComponent(term)}`;
  } catch {
    return null;
  }
}

type KoreanGloss = {
  cat: number;
  root: TrendCategoryCode;
  child: string;
  text: string;
};

// Limited, authored common-word glosses. Not verified Wikidata entity labels,
// not a translation service, and never used for identity or search queries.
const KOREAN_GLOSSES = new Map<string, KoreanGloss>([
  ["Semiconductor", { cat: 5, root: "IT_DIGITAL", child: "PC·하드웨어", text: "반도체" }],
  ["Artificial intelligence", { cat: 5, root: "IT_DIGITAL", child: "인공지능", text: "인공지능" }],
  ["Jacket", { cat: 68, root: "FASHION", child: "의류", text: "재킷" }],
  ["Coat", { cat: 68, root: "FASHION", child: "의류", text: "코트" }],
  ["Shoes", { cat: 68, root: "FASHION", child: "신발", text: "신발" }],
  ["Perfume", { cat: 44, root: "BEAUTY", child: "향수", text: "향수" }],
  ["Cosmetics", { cat: 44, root: "BEAUTY", child: "기타", text: "화장품" }],
]);

export function getExploreKoreanGloss(trend: TrendListItem): string | null {
  const gloss = KOREAN_GLOSSES.get(trend.title);
  const cat = getExploreCategory(trend.latest_source);
  const category = trend.categories[0];
  if (!gloss || cat !== gloss.cat || trend.categories.length !== 1 ||
      !category || category.parent.category_code !== gloss.root ||
      category.category_name !== gloss.child) {
    return null;
  }
  return gloss.text;
}
