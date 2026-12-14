#!/usr/bin/env node

// Download a bounded page range from a multipage PDF hosted on Wikimedia
// Commons.  Many regional archives mirror their scans there, which gives a
// stable fallback when the archive's Cloudflare-backed image host is down.

import fs from "node:fs";
import path from "node:path";

const [
  titleRaw,
  firstRaw,
  lastRaw,
  outputDir,
  widthRaw = "960",
  delayRaw = "350",
] =
  process.argv.slice(2);
if (!titleRaw || !firstRaw || !lastRaw || !outputDir) {
  throw new Error(
    "Usage: commons_pdf_pages.mjs FILE_TITLE FIRST_PAGE LAST_PAGE OUTPUT_DIR",
  );
}

const title = titleRaw.startsWith("File:") ? titleRaw : `File:${titleRaw}`;
const first = Number(firstRaw);
const last = Number(lastRaw);
const width = Number(widthRaw);
const delay = Number(delayRaw);
if (!Number.isInteger(first) || !Number.isInteger(last) || first < 1) {
  throw new Error("FIRST_PAGE and LAST_PAGE must be positive integers");
}
if (first > last) throw new Error("FIRST_PAGE must not exceed LAST_PAGE");
if (!Number.isInteger(width) || width < 320 || width > 1920) {
  throw new Error("Optional WIDTH must be an integer from 320 to 1920");
}
if (!Number.isInteger(delay) || delay < 250 || delay > 30000) {
  throw new Error("Optional DELAY_MS must be an integer from 250 to 30000");
}

const api = new URL("https://commons.wikimedia.org/w/api.php");
api.searchParams.set("action", "query");
api.searchParams.set("format", "json");
api.searchParams.set("prop", "imageinfo");
api.searchParams.set("iiprop", "url|mime|size");
api.searchParams.set("iiurlwidth", String(width));
api.searchParams.set("titles", title);

const metadataResponse = await fetch(api, {
  headers: { "user-agent": "genealogy-evidence-research/1.0" },
});
if (!metadataResponse.ok) {
  throw new Error(`Commons metadata HTTP ${metadataResponse.status}`);
}
const metadata = await metadataResponse.json();
const page = Object.values(metadata?.query?.pages ?? {})[0];
const info = page?.imageinfo?.[0];
if (!info?.thumburl || info.mime !== "application/pdf") {
  throw new Error(`Commons PDF not found: ${title}`);
}
if (last > info.pagecount) {
  throw new Error(`LAST_PAGE ${last} exceeds PDF page count ${info.pagecount}`);
}

const pageOneUrl = info.thumburl.split("?")[0];
if (!pageOneUrl.includes("/page1-")) {
  throw new Error(`Unexpected Commons thumbnail URL: ${pageOneUrl}`);
}
fs.mkdirSync(outputDir, { recursive: true });

const pause = (milliseconds) =>
  new Promise((resolve) => setTimeout(resolve, milliseconds));

for (let number = first; number <= last; number += 1) {
  const pageUrl = pageOneUrl.replace("/page1-", `/page${number}-`);
  let response;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    response = await fetch(pageUrl, {
      headers: { "user-agent": "genealogy-evidence-research/1.0" },
    });
    if (response.status !== 429) break;
    const retryAfter = Number(response.headers.get("retry-after"));
    await pause(
      Number.isFinite(retryAfter) ? retryAfter * 1000 : 3000 * 2 ** attempt,
    );
  }
  if (!response.ok) {
    throw new Error(`Commons page ${number}: HTTP ${response.status}`);
  }
  const target = path.join(
    outputDir,
    `page_${String(number).padStart(4, "0")}.jpg`,
  );
  fs.writeFileSync(target, Buffer.from(await response.arrayBuffer()));
  process.stdout.write(`${number}\t${target}\n`);
  await pause(delay);
}
