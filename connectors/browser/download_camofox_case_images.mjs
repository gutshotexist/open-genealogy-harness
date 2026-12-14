#!/usr/bin/env node

import { mkdir, stat, writeFile } from "node:fs/promises";
import path from "node:path";

const [tabId, userId, outputDir, frameSelector = "all"] = process.argv.slice(2);

if (!tabId || !userId || !outputDir) {
  console.error(
    "Usage: node download_camofox_case_images.mjs TAB_ID USER_ID OUTPUT_DIR [all|even|odd|FRAME_NUMBER]",
  );
  process.exit(2);
}

const apiBase = "http://127.0.0.1:9377";
const linksResponse = await fetch(
  `${apiBase}/tabs/${encodeURIComponent(tabId)}/links?userId=${encodeURIComponent(userId)}&limit=10000`,
);

if (!linksResponse.ok) {
  throw new Error(`CamoFox links HTTP ${linksResponse.status}`);
}

const linksPayload = await linksResponse.json();
if (!["all", "even", "odd"].includes(frameSelector) && !/^\d+$/.test(frameSelector)) {
  throw new Error(`Unknown frame selector: ${frameSelector}`);
}

const imageLinks = linksPayload.links.filter(({ url }) => {
  if (!/\.(?:jpe?g)$/i.test(url)) return false;
  if (frameSelector === "all") return true;

  const originalName = decodeURIComponent(path.basename(new URL(url).pathname));
  const match = originalName.match(/_(\d+)\.jpe?g$/i);
  if (!match) return false;
  if (/^\d+$/.test(frameSelector)) {
    return Number.parseInt(match[1], 10) === Number.parseInt(frameSelector, 10);
  }
  const parity = Number.parseInt(match[1], 10) % 2 === 0 ? "even" : "odd";
  return parity === frameSelector;
});

if (imageLinks.length === 0) {
  throw new Error("No JPEG links found on the current CamoFox page");
}

await mkdir(outputDir, { recursive: true });

let completed = 0;

async function downloadImage(imageLink, index) {
  const { url } = imageLink;
  const urlObject = new URL(url);
  const originalName = decodeURIComponent(path.basename(urlObject.pathname));
  const match = originalName.match(/_(\d+)\.jpe?g$/i);
  const outputName = match ? `${match[1]}.jpg` : originalName;
  const destination = path.join(outputDir, outputName);

  try {
    const existing = await stat(destination);
    if (existing.size > 1024) {
      completed += 1;
      process.stdout.write(
        `${String(completed).padStart(3, "0")}/${imageLinks.length} ${outputName} ${existing.size} existing\n`,
      );
      return;
    }
  } catch (error) {
    if (error?.code !== "ENOENT") throw error;
  }

  const expression = `
    (async () => {
      const response = await fetch(${JSON.stringify(url)}, { credentials: "include" });
      if (!response.ok) {
        return { ok: false, status: response.status, url: ${JSON.stringify(url)} };
      }
      const blob = await response.blob();
      const bytes = new Uint8Array(await blob.arrayBuffer());
      let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 32768) {
        binary += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
      }
      return {
        ok: true,
        status: response.status,
        mimeType: blob.type,
        size: blob.size,
        data: btoa(binary),
      };
    })()
  `;

  const evaluateResponse = await fetch(
    `${apiBase}/tabs/${encodeURIComponent(tabId)}/evaluate`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ userId, expression }),
    },
  );

  if (!evaluateResponse.ok) {
    throw new Error(
      `CamoFox evaluate HTTP ${evaluateResponse.status} for ${originalName}`,
    );
  }

  const evaluatePayload = await evaluateResponse.json();
  const result = evaluatePayload.result;
  if (!evaluatePayload.ok || !result?.ok || !result?.data) {
    throw new Error(
      `Image fetch failed for ${originalName}: ${JSON.stringify(evaluatePayload).slice(0, 500)}`,
    );
  }

  const data = Buffer.from(result.data, "base64");
  if (data.length !== result.size || result.mimeType !== "image/jpeg") {
    throw new Error(
      `Unexpected payload for ${originalName}: ${result.mimeType}, ${data.length}/${result.size} bytes`,
    );
  }

  await writeFile(destination, data);
  completed += 1;
  process.stdout.write(
    `${String(completed).padStart(3, "0")}/${imageLinks.length} ${outputName} ${data.length}\n`,
  );
}

const concurrency = 4;
let nextIndex = 0;

async function worker() {
  while (nextIndex < imageLinks.length) {
    const index = nextIndex;
    nextIndex += 1;
    await downloadImage(imageLinks[index], index);
  }
}

await Promise.all(Array.from({ length: concurrency }, () => worker()));
