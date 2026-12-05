const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

test("root redirects straight to inbox in open-access mode", () => {
    let destination;
    vm.runInNewContext(script, {
        location: { replace: value => { destination = value; } },
    });
    assert.equal(destination, "inbox.html");
});
