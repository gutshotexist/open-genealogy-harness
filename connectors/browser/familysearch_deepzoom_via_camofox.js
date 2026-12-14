#!/usr/bin/env node

/**
 * Save selected FamilySearch film frames through an already authorized
 * CamoFox tab. The script stores no cookies or credentials: it asks the
 * official viewer origin for the same Deep Zoom tiles the open page uses.
 *
 * Usage:
 *   node familysearch_deepzoom_via_camofox.js \
 *     TAB_ID FRAME_TABLE_TSV OUTPUT_DIR 431,432,433 [LEVEL]
 */

const fs = require("fs");
const path = require("path");

const [tabId, frameTablePath, outputDir, frameSpec, levelSpec] =
  process.argv.slice(2);
if (!tabId || !frameTablePath || !outputDir || !frameSpec) {
  console.error(
    "Usage: familysearch_deepzoom_via_camofox.js " +
      "TAB_ID FRAME_TABLE_TSV OUTPUT_DIR FRAME[,FRAME...] [LEVEL]"
  );
  process.exit(2);
}

const level = levelSpec === undefined ? 12 : Number(levelSpec);
if (!Number.isInteger(level) || level < 0) {
  throw new Error("LEVEL must be a non-negative integer");
}

const rows = fs
  .readFileSync(frameTablePath, "utf8")
  .trim()
  .split("\n")
  .slice(1)
  .map((line) => line.split("\t"));

const arkByFrame = new Map(
  rows.map((columns) => [Number(columns[1]), columns[2]])
);
const frames = frameSpec.split(",").map((value) => Number(value));
if (frames.some((frame) => !Number.isInteger(frame) || !arkByFrame.get(frame))) {
  throw new Error("One or more frame numbers are absent from the frame table");
}

fs.mkdirSync(outputDir, { recursive: true });

function viewerExpression(ark, requestedLevel) {
  return `(async()=>{
    const ark=${JSON.stringify(ark)};
    const level=${JSON.stringify(requestedLevel)};
    const tileSize=256;
    const root='https://www.familysearch.org/service/records/storage/deepzoomcloud/dz/v1/'+ark;
    const response=await fetch(root+'/image.xml');
    if(!response.ok) throw new Error('descriptor HTTP '+response.status);
    const xml=await response.text();
    const match=xml.match(/Width=\"(\\d+)\" Height=\"(\\d+)\"/);
    if(!match) throw new Error('image dimensions absent');
    const originalWidth=Number(match[1]);
    const originalHeight=Number(match[2]);
    const maxLevel=Math.ceil(Math.log2(Math.max(originalWidth,originalHeight)));
    const scale=Math.pow(2,level-maxLevel);
    const width=Math.ceil(originalWidth*scale);
    const height=Math.ceil(originalHeight*scale);
    const columns=Math.ceil(width/tileSize);
    const rows=Math.ceil(height/tileSize);
    const canvas=document.createElement('canvas');
    canvas.width=width;
    canvas.height=height;
    const context=canvas.getContext('2d');
    for(let row=0;row<rows;row++){
      for(let column=0;column<columns;column++){
        const tileResponse=await fetch(
          root+'/image_files/'+level+'/'+column+'_'+row+'.jpg'
        );
        if(!tileResponse.ok) {
          throw new Error('tile HTTP '+tileResponse.status+' '+column+','+row);
        }
        const bitmap=await createImageBitmap(await tileResponse.blob());
        context.drawImage(bitmap,column*tileSize,row*tileSize);
        bitmap.close();
      }
    }
    return {ark,level,width,height,data:canvas.toDataURL('image/png')};
  })()`;
}

async function main() {
  for (const frame of frames) {
    const ark = arkByFrame.get(frame);
    const response = await fetch(
      `http://127.0.0.1:9377/tabs/${encodeURIComponent(tabId)}/evaluate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userId: "genealogy",
          expression: viewerExpression(ark, level),
        }),
      }
    );
    if (!response.ok) {
      throw new Error(`CamoFox HTTP ${response.status} for frame ${frame}`);
    }
    const payload = await response.json();
    if (!payload.ok || !payload.result || !payload.result.data) {
      throw new Error(`No image returned for frame ${frame}`);
    }
    const encoded = payload.result.data.replace(/^data:image\/png;base64,/, "");
    const target = path.join(
      outputDir,
      `frame_${String(frame).padStart(4, "0")}_level${level}.png`
    );
    fs.writeFileSync(target, Buffer.from(encoded, "base64"));
    console.log(
      JSON.stringify({
        frame,
        ark,
        width: payload.result.width,
        height: payload.result.height,
        target,
      })
    );
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
