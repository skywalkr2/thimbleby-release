import { crc32 } from "node:zlib";

/** The parts of an office file in a zip with nothing compressed, as its format allows. */
function zipped(parts: Record<string, string>): Buffer {
  const files: Buffer[] = [];
  const listed: Buffer[] = [];
  let at = 0;
  for (const [name, body] of Object.entries(parts)) {
    const data = Buffer.from(body);
    // What the entry says of itself, the same in front of its bytes and in the list at the end: version, flags, method, time and
    // date, checksum, two sizes and the length of its name.
    const about = Buffer.alloc(26);
    about.writeUInt16LE(20, 0);
    about.writeUInt16LE(0x21, 8);
    about.writeUInt32LE(crc32(data), 10);
    about.writeUInt32LE(data.length, 14);
    about.writeUInt32LE(data.length, 18);
    about.writeUInt16LE(name.length, 22);
    files.push(Buffer.from("PK\x03\x04"), about, Buffer.from(name), data);
    const place = Buffer.alloc(14);
    place.writeUInt32LE(at, 10);
    listed.push(Buffer.from("PK\x01\x02\x14\x00"), about, place, Buffer.from(name));
    at += 30 + name.length + data.length;
  }
  const list = Buffer.concat(listed);
  const end = Buffer.alloc(18);
  const count = Object.keys(parts).length;
  end.writeUInt16LE(count, 4);
  end.writeUInt16LE(count, 6);
  end.writeUInt32LE(list.length, 8);
  end.writeUInt32LE(at, 12);
  return Buffer.concat([...files, list, Buffer.from("PK\x05\x06"), end]);
}

/** A one-sheet spreadsheet with one row: words, and a day kept the way spreadsheet programs keep one, as the number of days since
 * the end of 1899 in a cell whose format is a date. */
export function spreadsheet(words: string, day: string): Buffer {
  const number = Math.round((Date.parse(`${day}T00:00:00Z`) - Date.UTC(1899, 11, 30)) / 86_400_000);
  const schemas = `${"http"}://schemas.openxmlformats.org`; // the name the format gives its elements; nothing is fetched
  const main = `xmlns="${schemas}/spreadsheetml/2006/main"`;
  const links = `${schemas}/officeDocument/2006/relationships`;
  const link = (id: string, kind: string, target: string) => `<Relationship Id="${id}" Type="${links}/${kind}" Target="${target}"/>`;
  return zipped({
    "xl/workbook.xml": `<workbook ${main} xmlns:r="${links}"><sheets><sheet name="Dates" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    "xl/_rels/workbook.xml.rels": `<Relationships xmlns="${schemas}/package/2006/relationships">${link("rId1", "worksheet", "worksheets/sheet1.xml")}${link("rId2", "styles", "styles.xml")}</Relationships>`,
    "xl/styles.xml": `<styleSheet ${main}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>`,
    "xl/worksheets/sheet1.xml": `<worksheet ${main}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>${words}</t></is></c><c r="B1" s="1"><v>${number}</v></c></row></sheetData></worksheet>`,
  });
}
