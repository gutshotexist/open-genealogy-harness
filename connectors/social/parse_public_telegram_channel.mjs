#!/usr/bin/env node

// Parse saved HTML pages of a public Telegram channel (t.me/s/<channel>) into
// messages.jsonl/tsv, a URL list and keyword hits.
//
// Usage: node parse_public_telegram_channel.mjs --input DIR --channel NAME \
//   --output DIR [--patterns patterns.tsv]

import fs from "node:fs";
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

function argsFrom(argv) {
  const result = {};
  for (let i = 0; i < argv.length; i += 2) {
    result[argv[i].replace(/^--/u, "")] = argv[i + 1];
  }
  return result;
}

function decodeHtml(value) {
  const named = new Map([
    ["amp", "&"], ["lt", "<"], ["gt", ">"], ["quot", "\""],
    ["apos", "'"], ["nbsp", " "], ["ndash", "–"], ["mdash", "—"],
    ["hellip", "…"], ["laquo", "«"], ["raquo", "»"], ["copy", "©"],
  ]);
  return value
    .replace(/&#x([0-9a-f]+);/giu, (_, hex) => String.fromCodePoint(Number.parseInt(hex, 16)))
    .replace(/&#([0-9]+);/gu, (_, decimal) => String.fromCodePoint(Number.parseInt(decimal, 10)))
    .replace(/&([a-z]+);/giu, (entity, name) => named.get(name.toLowerCase()) ?? entity);
}

function htmlToText(value) {
  return decodeHtml(value)
    .replace(/<br\s*\/?>/giu, "\n")
    .replace(/<\/(?:p|div|li|h[1-6]|tr)>/giu, "\n")
    .replace(/<li[^>]*>/giu, "• ")
    .replace(/<[^>]+>/gu, "")
    .replace(/\u00a0/gu, " ")
    .replace(/\r/gu, "")
    .replace(/[ \t]+\n/gu, "\n")
    .replace(/\n[ \t]+/gu, "\n")
    .replace(/\n{3,}/gu, "\n\n")
    .trim();
}

function tsvCell(value) {
  return String(value ?? "")
    .replace(/\t/gu, " ")
    .replace(/\r?\n/gu, " ↵ ")
    .replace(/\s{2,}/gu, " ")
    .trim();
}

function writeTsv(filePath, header, rows) {
  fs.writeFileSync(
    filePath,
    [header, ...rows].map((row) => row.map(tsvCell).join("\t")).join("\n") + "\n",
  );
}

const defaultPatterns = [
  ["familysearch", /FamilySearch/giu],
  ["yandex_archive", /Яндекс[а-яё\s-]*Архив[а-яё]*/giu],
  ["metric_books", /метрическ[а-яё]*/giu],
  ["revision", /ревизск[а-яё]*/giu],
  ["family_lists", /посемейн[а-яё]*/giu],
  ["confession_rolls", /исповедн[а-яё]*/giu],
  ["resettlement", /переселен[а-яё]*/giu],
  ["court", /судебн[а-яё]*/giu],
];

// Pass --patterns file.tsv with your own surnames and places ("label<TAB>regex").
const patternsFile = argsFrom(process.argv.slice(2)).patterns;
const patterns = patternsFile
  ? [...defaultPatterns, ...loadPatterns(patternsFile, "giu")]
  : defaultPatterns;

const args = argsFrom(process.argv.slice(2));
for (const required of ["channel", "input", "output"]) {
  if (!args[required]) throw new Error(`Missing --${required}`);
}

const inputFiles = fs.readdirSync(args.input)
  .filter((name) => name.endsWith(".html"))
  .sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
const messages = new Map();

for (const file of inputFiles) {
  const html = fs.readFileSync(path.join(args.input, file), "utf8");
  const marker = new RegExp(`data-post="${args.channel}/(\\d+)"`, "gu");
  const positions = [...html.matchAll(marker)];
  for (let index = 0; index < positions.length; index += 1) {
    const match = positions[index];
    const id = Number.parseInt(match[1], 10);
    if (messages.has(id)) continue;
    const end = positions[index + 1]?.index ?? html.length;
    const segment = html.slice(match.index, end);
    const date = segment.match(/datetime="([^"]+)"/u)?.[1] ?? "";
    const textMatch = segment.match(/<div class="tgme_widget_message_text[^>]*>([\s\S]*?)<\/div>/u);
    const text = textMatch ? htmlToText(textMatch[1]) : "";
    const urls = [...segment.matchAll(/href="(https?:\/\/[^"#]+)"/gu)]
      .map((item) => decodeHtml(item[1]))
      .filter((url, urlIndex, all) => all.indexOf(url) === urlIndex);
    const repliesTag = segment.match(/<a[^>]*class="[^"]*tgme_widget_message_replies[^"]*"[^>]*>[\s\S]*?<\/a>/u)?.[0]
      ?? segment.match(/<a[^>]*href="[^"]+"[^>]*class="[^"]*tgme_widget_message_replies[^"]*"[^>]*>[\s\S]*?<\/a>/u)?.[0]
      ?? "";
    const repliesUrl = repliesTag.match(/href="([^"]+)"/u)?.[1] ?? "";
    const repliesText = repliesTag ? htmlToText(repliesTag) : "";
    const views = htmlToText(segment.match(/<span class="tgme_widget_message_views">([\s\S]*?)<\/span>/u)?.[1] ?? "");
    messages.set(id, {
      id,
      datetime: date,
      text,
      urls,
      replies_url: decodeHtml(repliesUrl),
      replies_text: repliesText,
      views,
      public_url: `https://t.me/${args.channel}/${id}`,
      captured_from: file,
    });
  }
}

const ordered = [...messages.values()].sort((a, b) => a.id - b.id);
fs.mkdirSync(args.output, { recursive: true });
fs.writeFileSync(
  path.join(args.output, "messages.jsonl"),
  ordered.map((message) => JSON.stringify(message)).join("\n") + "\n",
);
writeTsv(
  path.join(args.output, "messages.tsv"),
  ["message_id", "datetime", "public_url", "captured_from", "views", "replies_text", "replies_url", "text", "urls"],
  ordered.map((message) => [
    message.id, message.datetime, message.public_url, message.captured_from,
    message.views, message.replies_text, message.replies_url, message.text,
    message.urls.join(" | "),
  ]),
);

const urlRows = [];
const hitRows = [];
for (const message of ordered) {
  for (const url of message.urls) urlRows.push([message.id, message.public_url, url]);
  for (const [label, pattern] of patterns) {
    pattern.lastIndex = 0;
    for (const match of message.text.matchAll(pattern)) {
      const start = Math.max(0, match.index - 240);
      const end = Math.min(message.text.length, match.index + match[0].length + 240);
      hitRows.push([message.id, message.datetime, message.public_url, label, match[0], message.text.slice(start, end)]);
    }
  }
}
writeTsv(path.join(args.output, "urls.tsv"), ["message_id", "public_url", "linked_url"], urlRows);
writeTsv(
  path.join(args.output, "target-hits.tsv"),
  ["message_id", "datetime", "public_url", "pattern", "match", "context"],
  hitRows,
);

const summary = {
  channel: args.channel,
  html_files: inputFiles.length,
  unique_messages: ordered.length,
  first_message_id: ordered.at(0)?.id ?? null,
  last_message_id: ordered.at(-1)?.id ?? null,
  messages_with_text: ordered.filter((message) => message.text).length,
  messages_with_reply_links: ordered.filter((message) => message.replies_url).length,
  unique_linked_urls: new Set(urlRows.map((row) => row[2])).size,
  target_hits: hitRows.length,
};
fs.writeFileSync(path.join(args.output, "summary.json"), JSON.stringify(summary, null, 2) + "\n");
console.log(JSON.stringify(summary, null, 2));
