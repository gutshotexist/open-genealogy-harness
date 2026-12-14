#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

function usage() {
  console.error(
    "Usage: fetch_yandex_archive_inventory.mjs <build-id> <inventory-id> <output-dir>",
  );
  process.exit(2);
}

const [buildId, inventoryId, outputDir] = process.argv.slice(2);
if (!buildId || !inventoryId || !outputDir) usage();

const delay = (milliseconds) =>
  new Promise((resolve) => setTimeout(resolve, milliseconds));
const requestDelayMs = Number(process.env.YANDEX_FETCH_DELAY_MS ?? "3250");
const maxAttempts = Number(process.env.YANDEX_FETCH_MAX_ATTEMPTS ?? "8");
if (
  !Number.isFinite(requestDelayMs) ||
  requestDelayMs < 0 ||
  !Number.isInteger(maxAttempts) ||
  maxAttempts < 1
) {
  throw new Error("Invalid YANDEX_FETCH_DELAY_MS or YANDEX_FETCH_MAX_ATTEMPTS");
}

const sha256 = (value) =>
  createHash("sha256").update(value).digest("hex");

function extractJson(raw) {
  const marker = "Markdown Content:\n";
  const markerIndex = raw.indexOf(marker);
  if (markerIndex === -1) {
    throw new Error("Jina response has no Markdown Content marker");
  }
  return raw.slice(markerIndex + marker.length).trim();
}

async function fetchRelay(relayUrl, pageNum) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const response = await fetch(relayUrl, {
      headers: {
        Accept: "text/plain",
        "User-Agent": "genealogy-evidence-research/1.0",
      },
    });
    if (response.ok) return response;
    if (
      (response.status !== 429 && response.status < 500) ||
      attempt === maxAttempts
    ) {
      throw new Error(
        `Inventory page ${pageNum}: HTTP ${response.status} after ${attempt} attempt(s)`,
      );
    }
    await delay(Math.min(60_000, 5_000 * 2 ** (attempt - 1)));
  }
  throw new Error(`Inventory page ${pageNum}: unreachable retry state`);
}

await mkdir(outputDir, { recursive: true });
const pages = [];
const files = [];
let totalPages = 1;
let inventory = null;
let breadcrumbs = null;

for (let pageNum = 1; pageNum <= totalPages; pageNum += 1) {
  const params = new URLSearchParams();
  if (pageNum > 1) params.set("pageNum", String(pageNum));
  const suffix = params.size ? `?${params}` : "";
  const sourceUrl =
    `http://ya.ru/archive/_next/data/${buildId}/catalog/${inventoryId}.json${suffix}`;
  const relayUrl = `https://r.jina.ai/${sourceUrl}`;
  const response = await fetchRelay(relayUrl, pageNum);
  const raw = await response.text();
  const jsonText = extractJson(raw);
  const parsed = JSON.parse(jsonText);
  const props = parsed?.pageProps;
  if (
    props?.currentNode?.id !== inventoryId ||
    !Array.isArray(props?.childNodes)
  ) {
    throw new Error(`Inventory page ${pageNum}: malformed response`);
  }
  if (Number(props.currentPage) !== pageNum) {
    throw new Error(
      `Inventory page ${pageNum}: response identifies page ${String(props.currentPage)}`,
    );
  }
  if (pageNum === 1) {
    totalPages = Number(props.totalPages);
    inventory = props.currentNode;
    breadcrumbs = props.breadcrumbs;
  }

  const padded = String(pageNum).padStart(3, "0");
  const rawName = `page-${padded}.relay.txt`;
  const jsonName = `page-${padded}.json`;
  await writeFile(path.join(outputDir, rawName), raw, "utf8");
  await writeFile(path.join(outputDir, jsonName), `${jsonText}\n`, "utf8");
  pages.push({
    pageNum,
    sourceUrl,
    relayUrl,
    rawName,
    rawSha256: sha256(raw),
    jsonName,
    jsonSha256: sha256(`${jsonText}\n`),
    fileCount: props.childNodes.length,
  });
  files.push(...props.childNodes);
  console.log(`${pageNum}/${totalPages}\t${props.childNodes.length}`);
  await delay(requestDelayMs);
}

const manifest = {
  accessDate: new Date().toISOString().slice(0, 10),
  nextBuildId: buildId,
  inventoryId,
  acquisition: {
    route:
      "Yandex public Next.js inventory JSON relayed verbatim in Jina Reader output",
    authenticatedSessionUsed: false,
  },
  inventory,
  breadcrumbs,
  expectedTotalPages: totalPages,
  capturedPages: pages.length,
  capturedFiles: files.length,
  pages,
  files,
};
await writeFile(
  path.join(outputDir, "manifest.json"),
  `${JSON.stringify(manifest, null, 2)}\n`,
  "utf8",
);
