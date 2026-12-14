#!/usr/bin/env node

import { createHash } from "node:crypto";
import { readdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { readFileSync } from "node:fs";

// Load "label<TAB>regex" lines (comments with #) into [label, RegExp] pairs.
function loadPatterns(filePath, flags) {
  return readFileSync(filePath, "utf8")
    .split(/\r?\n/u)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"))
    .map((line) => {
      const [label, ...rest] = line.split("\t");
      return [label, new RegExp(rest.join("\t"), flags)];
    });
}

function usage() {
  console.error(
    "Usage: analyze_yandex_archive_corpus.mjs <catalog-id> <build-id> <corpus-dir> <patterns.tsv>",
  );
  process.exit(2);
}

const [catalogId, buildId, corpusDir, patternsFile] = process.argv.slice(2);
if (!catalogId || !buildId || !corpusDir || !patternsFile) usage();

const jsonDir = path.join(corpusDir, "next-data");
const rawDir = path.join(corpusDir, "jina-raw");
const pageFiles = (await readdir(jsonDir))
  .filter((name) => /^page-\d{3}\.json$/.test(name))
  .sort();

const sha256 = (value) =>
  createHash("sha256").update(value).digest("hex");
const tsv = (value) =>
  String(value ?? "")
    .replace(/\r?\n/g, " ")
    .replace(/\t/g, " ")
    .replace(/\s+/g, " ")
    .trim();

// Target names live in a TSV file ("label<TAB>regex"), e.g. examples/patterns.tsv.
const targetPatterns = loadPatterns(patternsFile, "iu");

const manifestPages = [];
const textRows = ["page\timage_id\tblock_index\tblock_id\ttext"];
const pageRows = ["page\timage_id\timage_name\ttext"];
const hitRows = ["page\timage_id\tblock_index\tlabels\ttext"];
let breadcrumbs = null;
let totalPages = null;

for (const fileName of pageFiles) {
  const pageNumber = Number(fileName.slice(5, 8));
  const jsonPath = path.join(jsonDir, fileName);
  const rawPath = path.join(rawDir, fileName.replace(/\.json$/, ".txt"));
  const jsonBytes = await readFile(jsonPath);
  const rawBytes = await readFile(rawPath);
  const parsed = JSON.parse(jsonBytes.toString("utf8"));
  const pageProps = parsed.pageProps;
  const node = pageProps.currentNode;

  if (node.parentId !== catalogId || node.sheetPageNumber !== pageNumber) {
    throw new Error(`Unexpected identity in ${fileName}`);
  }

  breadcrumbs ??= pageProps.breadcrumbs;
  totalPages ??= pageProps.totalPages;
  const blocks = node.textBlocks ?? [];
  const allText = blocks.map((block) => tsv(block.text)).join(" | ");

  blocks.forEach((block, blockIndex) => {
    const cleanText = tsv(block.text);
    textRows.push(
      [pageNumber, node.id, blockIndex, block.id, cleanText].join("\t"),
    );
    const labels = targetPatterns
      .filter(([, pattern]) => pattern.test(cleanText))
      .map(([label]) => label);
    if (labels.length > 0) {
      hitRows.push(
        [pageNumber, node.id, blockIndex, labels.join(","), cleanText].join(
          "\t",
        ),
      );
    }
  });

  pageRows.push([pageNumber, node.id, node.name, allText].join("\t"));
  manifestPages.push({
    page: pageNumber,
    imageId: node.id,
    imageName: node.name,
    namepath: node.namepath,
    originalImageSize: node.originalImageSize,
    textBlockCount: blocks.length,
    jsonSha256: sha256(jsonBytes),
    relayRawSha256: sha256(rawBytes),
    yandexCatalogUrl: `https://ya.ru/archive/catalog/${catalogId}/${pageNumber}`,
    yandexNextDataSourceUrl: `http://ya.ru/archive/_next/data/${buildId}/catalog/${catalogId}/${pageNumber}.json`,
    relayUrl: `https://r.jina.ai/http://ya.ru/archive/_next/data/${buildId}/catalog/${catalogId}/${pageNumber}.json`,
  });
}

const manifest = {
  accessDate: "2026-08-18",
  catalogId,
  nextBuildId: buildId,
  acquisition: {
    route: "Yandex public Next.js JSON relayed verbatim in Jina Reader output",
    authenticatedSessionUsed: false,
    note: "Each relay wrapper is retained alongside the extracted Yandex JSON.",
  },
  expectedTotalPages: totalPages,
  capturedPages: manifestPages.length,
  breadcrumbs,
  pages: manifestPages,
};

await writeFile(
  path.join(corpusDir, "manifest.json"),
  `${JSON.stringify(manifest, null, 2)}\n`,
  "utf8",
);
await writeFile(
  path.join(corpusDir, "text-blocks.tsv"),
  `${textRows.join("\n")}\n`,
  "utf8",
);
await writeFile(
  path.join(corpusDir, "page-text.tsv"),
  `${pageRows.join("\n")}\n`,
  "utf8",
);
await writeFile(
  path.join(corpusDir, "target-hits.tsv"),
  `${hitRows.join("\n")}\n`,
  "utf8",
);

const checksumRows = [];
for (const page of manifestPages) {
  const padded = String(page.page).padStart(3, "0");
  checksumRows.push(
    `${page.relayRawSha256}  jina-raw/page-${padded}.txt`,
    `${page.jsonSha256}  next-data/page-${padded}.json`,
  );
}
await writeFile(
  path.join(corpusDir, "SHA256SUMS"),
  `${checksumRows.join("\n")}\n`,
  "utf8",
);

console.log(
  JSON.stringify(
    {
      capturedPages: manifestPages.length,
      expectedTotalPages: totalPages,
      textBlocks: textRows.length - 1,
      targetHits: hitRows.length - 1,
    },
    null,
    2,
  ),
);
