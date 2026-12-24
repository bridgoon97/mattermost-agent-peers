// No CLI, user extensions, credentials, model or file paths from the request.
import {readFileSync} from "node:fs";
import {createReadTool} from "/sdk/dist/core/tools/read.js";

if (process.versions.node !== "24.18.0") throw Error("Unvalidated Node runtime");
const {text, first, count} = JSON.parse(readFileSync(0, "utf8"));
const check = path => {
  if (path !== "/input.txt") throw Error("Unexpected resource");
};
const read = createReadTool("/", {operations: {
  access: async path => check(path),
  readFile: async path => { check(path); return Buffer.from(text); }
}});
const result = await read.execute("read", {path: "input.txt", offset: first, limit: count});
if (result.content.length !== 1 || result.content[0].type !== "text") throw Error("Expected text");
process.stdout.write(JSON.stringify(result.content[0].text));
