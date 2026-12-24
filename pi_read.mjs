// A sealed virtual input. No host paths, CLI discovery, credentials or model.
import {readFileSync} from "node:fs";
import {createReadTool} from "/sdk/dist/core/tools/read.js";
import {createLsTool} from "/sdk/dist/core/tools/ls.js";
import {createFindTool} from "/sdk/dist/core/tools/find.js";

if (process.versions.node !== "24.18.0") throw Error("Unvalidated Node runtime");
const input = JSON.parse(readFileSync(0, "utf8"));
const requirePath = (actual, expected) => {
  if (actual !== expected) throw Error("Unexpected resource");
};

async function execute() {
  if (input.op === "read") {
    const read = createReadTool("/", {operations: {
      access: async path => requirePath(path, "/input.txt"),
      readFile: async path => {
        requirePath(path, "/input.txt");
        return Buffer.from(input.text);
      }
    }});
    return read.execute("read", {path: "input.txt", offset: input.first, limit: input.count});
  }
  const {entries, name} = input;
  if (!Array.isArray(entries) || entries.length > 24) throw Error("Invalid manifest");
  const exists = async path => path === "/virtual";
  if (input.op === "pi_ls") {
    const items = new Map(entries.map(item => [item.replace(/\/$/, ""), item.endsWith("/")]));
    const ls = createLsTool("/virtual", {operations: {
      exists,
      readdir: async path => {
        requirePath(path, "/virtual");
        return [...items.keys()];
      },
      stat: async path => {
        if (path === "/virtual") return {isDirectory: () => true};
        const key = path.slice("/virtual/".length);
        requirePath(path, "/virtual/" + key);
        if (!items.has(key)) throw Error("Not in manifest");
        return {isDirectory: () => items.get(key)};
      }
    }});
    return ls.execute("ls", {path: ".", limit: 25});
  }
  if (input.op === "pi_find") {
    // Supplying glob is essential: never allow fd discovery or downloads.
    const find = createFindTool("/virtual", {operations: {
      exists,
      glob: async (pattern, path) => {
        requirePath(path, "/virtual");
        if (pattern !== name) throw Error("Invalid literal");
        return entries.filter(s => !s.endsWith("/") && s.split("/").at(-1).includes(pattern));
      }
    }});
    return find.execute("find", {path: ".", pattern: name, limit: 25});
  }
  throw Error("Unknown operation");
}

const result = await execute();
if (result.content.length !== 1 || result.content[0].type !== "text") throw Error("Expected text");
process.stdout.write(JSON.stringify(result.content[0].text));
