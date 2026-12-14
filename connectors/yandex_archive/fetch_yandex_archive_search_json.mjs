#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

function usage() {
  console.error(
    "Usage: fetch_yandex_archive_search_json.mjs <build-id> <fileId|fundId|inventoryId|archiveId|global> <scope-id|-> <output-dir> <query> [query ...]",
  );
  process.exit(2);
}

const [buildId, scopeParam, scopeId, outputDir, ...queries] =
  process.argv.slice(2);
if (
  !buildId ||
  !["fileId", "fundId", "inventoryId", "archiveId", "global"].includes(scopeParam) ||
  !scopeId ||
  !outputDir ||
  queries.length === 0
) {
  usage();
}

const sha256 = (value) =>
  createHash("sha256").update(value).digest("hex");
const delay = (milliseconds) =>
  new Promise((resolve) => setTimeout(resolve, milliseconds));
const requestDelayMs = Number(process.env.YANDEX_SEARCH_DELAY_MS ?? "3250");
const maxAttempts = Number(process.env.YANDEX_SEARCH_MAX_ATTEMPTS ?? "8");
const pageLimit = Number(process.env.YANDEX_SEARCH_PAGE_LIMIT ?? "0");
const fuzzy = process.env.YANDEX_SEARCH_FUZZY === "1";
const accessDate = process.env.YANDEX_SEARCH_ACCESS_DATE ??
  new Date().toISOString().slice(0, 10);

if (
  !Number.isFinite(requestDelayMs) ||
  requestDelayMs < 0 ||
  !Number.isInteger(maxAttempts) ||
  maxAttempts < 1 ||
  !Number.isInteger(pageLimit) ||
  pageLimit < 0
) {
  throw new Error("Invalid search delay or retry count");
}

function extractJson(raw) {
  const marker = "Markdown Content:\n";
  const markerIndex = raw.indexOf(marker);
  if (markerIndex === -1) {
    throw new Error("Jina response has no Markdown Content marker");
  }
  return raw.slice(markerIndex + marker.length).trim();
}

async function fetchRelay(relayUrl, label) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    let response;
    try {
      response = await fetch(relayUrl, {
        headers: {
          Accept: "text/plain",
          "User-Agent": "genealogy-evidence-research/1.0",
        },
      });
    } catch (error) {
      if (attempt === maxAttempts) {
        throw new Error(
          `${label}: relay request failed after ${attempt} attempt(s)`,
          { cause: error },
        );
      }
      await delay(Math.min(60_000, 5_000 * 2 ** (attempt - 1)));
      continue;
    }
    if (response.ok) return response;
    if (
      (response.status !== 429 && response.status < 500) ||
      attempt === maxAttempts
    ) {
      throw new Error(
        `${label}: relay returned HTTP ${response.status} after ${attempt} attempt(s)`,
      );
    }
    const retryAfter = Number(response.headers.get("retry-after"));
    const backoffMs = Number.isFinite(retryAfter) && retryAfter > 0
      ? retryAfter * 1000
      : Math.min(60_000, 5_000 * 2 ** (attempt - 1));
    await delay(backoffMs);
  }
  throw new Error(`${label}: unreachable retry state`);
}

await mkdir(outputDir, { recursive: true });
const manifestQueries = [];

for (let queryIndex = 0; queryIndex < queries.length; queryIndex += 1) {
  const query = queries[queryIndex];
  const queryKey = `${String(queryIndex + 1).padStart(2, "0")}-${sha256(query).slice(0, 12)}`;
  const queryDir = path.join(outputDir, queryKey);
  await mkdir(queryDir, { recursive: true });

  const pages = [];
  let totalPages = 1;
  let reportedTotalPages = null;
  let totalDocs = null;
  for (let pageNum = 1; pageNum <= totalPages; pageNum += 1) {
    const params = new URLSearchParams({
      index: "archive",
      text: query,
      pageNum: String(pageNum),
    });
    if (scopeParam !== "global") params.set(scopeParam, scopeId);
    if (fuzzy) params.set("fuzzy", "1");
    const sourceUrl =
      `http://ya.ru/archive/_next/data/${buildId}/search.json?${params}`;
    const relayUrl = `https://r.jina.ai/${sourceUrl}`;
    const response = await fetchRelay(relayUrl, `${query}, page ${pageNum}`);
    const raw = await response.text();
    const jsonText = extractJson(raw);
    const parsed = JSON.parse(jsonText);
    const props = parsed?.pageProps;
    if (!props || !Array.isArray(props.items)) {
      throw new Error(`${query}, page ${pageNum}: malformed search JSON`);
    }
    if (pageNum === 1) {
      reportedTotalPages = Number(props.totalPages);
      totalDocs = Number(props.totalDocs);
      if (!Number.isInteger(reportedTotalPages) || reportedTotalPages < 0) {
        throw new Error(`${query}: invalid totalPages`);
      }
      totalPages = reportedTotalPages;
      if (pageLimit > 0) totalPages = Math.min(totalPages, pageLimit);
    }

    const padded = String(pageNum).padStart(3, "0");
    const rawName = `page-${padded}.relay.txt`;
    const jsonName = `page-${padded}.json`;
    await writeFile(path.join(queryDir, rawName), raw, "utf8");
    await writeFile(path.join(queryDir, jsonName), `${jsonText}\n`, "utf8");
    pages.push({
      pageNum,
      sourceUrl,
      relayUrl,
      rawName,
      rawSha256: sha256(raw),
      jsonName,
      jsonSha256: sha256(`${jsonText}\n`),
      itemCount: props.items.length,
      items: props.items.map((item) => ({
        id: item.id,
        parentId: item.parentId,
        sheetPageNumber: item.sheetPageNumber,
        dateFrom: item.dateFrom,
        dateTo: item.dateTo,
        snippet: item.snippet,
      })),
    });
    console.log(`${query}\t${pageNum}/${totalPages}\t${totalDocs}`);
    await delay(requestDelayMs);
  }

  manifestQueries.push({
    query,
    queryKey,
    fuzzy,
    totalDocs,
    totalPages: reportedTotalPages,
    capturedPages: pages.length,
    pageLimit: pageLimit || null,
    truncated: pageLimit > 0 && totalDocs > pages.reduce((sum, page) => sum + page.itemCount, 0),
    pages,
  });
}

const manifest = {
  accessDate,
  nextBuildId: buildId,
  scopeParam,
  scopeId: scopeParam === "global" ? null : scopeId,
  fuzzy,
  acquisition: {
    route:
      "Yandex public Next.js search JSON relayed verbatim in Jina Reader output",
    authenticatedSessionUsed: false,
  },
  queries: manifestQueries,
};
await writeFile(
  path.join(outputDir, "manifest.json"),
  `${JSON.stringify(manifest, null, 2)}\n`,
  "utf8",
);
