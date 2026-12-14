#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

function usage() {
  console.error(
    "Usage: fetch_yandex_archive_search_results.mjs <fileId|fundId|inventoryId|archiveId> <scope-id> <output-dir> <query> [query ...]",
  );
  process.exit(2);
}

const [scopeParam, scopeId, outputDir, ...queries] = process.argv.slice(2);
if (
  !["fileId", "fundId", "inventoryId", "archiveId"].includes(scopeParam) ||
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
const fuzzy = process.env.YANDEX_SEARCH_FUZZY === "1";

if (
  !Number.isFinite(requestDelayMs) ||
  requestDelayMs < 0 ||
  !Number.isInteger(maxAttempts) ||
  maxAttempts < 1
) {
  throw new Error("Invalid search delay or retry count");
}

await mkdir(outputDir, { recursive: true });
const results = [];

for (let index = 0; index < queries.length; index += 1) {
  const query = queries[index];
  const params = new URLSearchParams({
    index: "archive",
    text: query,
    [scopeParam]: scopeId,
  });
  if (fuzzy) params.set("fuzzy", "1");
  const sourceUrl = `http://ya.ru/archive/search?${params}`;
  const relayUrl = `https://r.jina.ai/${sourceUrl}`;

  let response;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    response = await fetch(relayUrl, {
      headers: {
        Accept: "text/plain",
        "User-Agent": "genealogy-evidence-research/1.0",
      },
    });
    if (response.ok) break;
    if (
      (response.status !== 429 && response.status < 500) ||
      attempt === maxAttempts
    ) {
      throw new Error(
        `${query}: relay returned HTTP ${response.status} after ${attempt} attempt(s)`,
      );
    }
    const retryAfter = Number(response.headers.get("retry-after"));
    const backoffMs = Number.isFinite(retryAfter) && retryAfter > 0
      ? retryAfter * 1000
      : Math.min(60_000, 5_000 * 2 ** (attempt - 1));
    await delay(backoffMs);
  }

  const body = await response.text();
  const digest = sha256(body);
  const fileName = `${String(index + 1).padStart(2, "0")}-${sha256(query).slice(0, 12)}.txt`;
  await writeFile(path.join(outputDir, fileName), body, "utf8");

  const countMatch = body.match(
    /В выбранн[^\n]*?найден[^\d\n]*([0-9]+)\s+результат/u,
  );
  const empty = body.includes("Ничего не нашлось по запросу");
  results.push({
    query,
    fuzzy,
    sourceUrl,
    relayUrl,
    fileName,
    sha256: digest,
    resultCount: countMatch ? Number(countMatch[1]) : empty ? 0 : null,
  });
  console.log(`${query}\t${results.at(-1).resultCount}\t${digest}`);
  await delay(requestDelayMs);
}

const manifest = {
  accessDate: "2026-08-18",
  scopeParam,
  scopeId,
  fuzzy,
  acquisition: {
    route: "Public Yandex Archive search page relayed verbatim by Jina Reader",
    authenticatedSessionUsed: false,
  },
  results,
};
await writeFile(
  path.join(outputDir, "manifest.json"),
  `${JSON.stringify(manifest, null, 2)}\n`,
  "utf8",
);
