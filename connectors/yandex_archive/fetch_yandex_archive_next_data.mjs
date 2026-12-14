#!/usr/bin/env node

import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

function usage() {
  console.error(
    "Usage: fetch_yandex_archive_next_data.mjs <catalog-id> <build-id> <from-page> <to-page> <output-dir>",
  );
  process.exit(2);
}

const [catalogId, buildId, fromRaw, toRaw, outputDir] = process.argv.slice(2);
if (!catalogId || !buildId || !fromRaw || !toRaw || !outputDir) usage();

const fromPage = Number(fromRaw);
const toPage = Number(toRaw);
if (
  !Number.isInteger(fromPage) ||
  !Number.isInteger(toPage) ||
  fromPage < 1 ||
  toPage < fromPage
) {
  usage();
}

const rawDir = path.join(outputDir, "jina-raw");
const jsonDir = path.join(outputDir, "next-data");
await mkdir(rawDir, { recursive: true });
await mkdir(jsonDir, { recursive: true });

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

async function fetchRelay(relayUrl, pageNumber) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const response = await fetch(relayUrl, {
      headers: {
        Accept: "text/plain",
        "User-Agent": "genealogy-evidence-research/1.0",
      },
    });
    if (response.ok) return response;

    const retryable = response.status === 429 || response.status >= 500;
    if (!retryable || attempt === maxAttempts) {
      throw new Error(
        `Page ${pageNumber}: relay returned HTTP ${response.status} after ${attempt} attempt(s)`,
      );
    }

    const retryAfter = Number(response.headers.get("retry-after"));
    const backoffMs = Number.isFinite(retryAfter) && retryAfter > 0
      ? retryAfter * 1000
      : Math.min(60_000, 5_000 * 2 ** (attempt - 1));
    console.error(
      `Page ${pageNumber}: HTTP ${response.status}; retry ${attempt + 1}/${maxAttempts} in ${backoffMs} ms`,
    );
    await delay(backoffMs);
  }
  throw new Error(`Page ${pageNumber}: unreachable retry state`);
}

for (let pageNumber = fromPage; pageNumber <= toPage; pageNumber += 1) {
  const padded = String(pageNumber).padStart(3, "0");
  const rawPath = path.join(rawDir, `page-${padded}.txt`);
  const jsonPath = path.join(jsonDir, `page-${padded}.json`);
  const sourceUrl = `http://ya.ru/archive/_next/data/${buildId}/catalog/${catalogId}/${pageNumber}.json`;
  const relayUrl = `https://r.jina.ai/${sourceUrl}`;

  let raw;
  let jsonText;
  let parsed;

  try {
    raw = await readFile(rawPath, "utf8");
    jsonText = extractJson(raw);
    parsed = JSON.parse(jsonText);
  } catch {
    const response = await fetchRelay(relayUrl, pageNumber);
    raw = await response.text();
    jsonText = extractJson(raw);
    parsed = JSON.parse(jsonText);
    await writeFile(rawPath, raw, "utf8");
  }

  const node = parsed?.pageProps?.currentNode;
  if (node?.parentId !== catalogId) {
    throw new Error(
      `Page ${pageNumber}: unexpected parentId ${String(node?.parentId)}`,
    );
  }
  if (node?.sheetPageNumber !== pageNumber) {
    throw new Error(
      `Page ${pageNumber}: response identifies sheet ${String(node?.sheetPageNumber)}`,
    );
  }

  await writeFile(jsonPath, `${JSON.stringify(parsed)}\n`, "utf8");
  console.log(
    `${pageNumber}\t${node.id}\t${node.name}\t${sha256(jsonText)}`,
  );
  await delay(requestDelayMs);
}
