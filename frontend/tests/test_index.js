const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

for (const [token, expected] of [[null, "login.html"], ["access-token", "inbox.html"]]) {
    test(`root redirects ${token ? "signed-in" : "signed-out"} users`, () => {
        let destination;
        vm.runInNewContext(script, {
            localStorage: { getItem: key => key === "authToken" ? token : null },
            window: { location: { replace: value => { destination = value; } } },
        });
        assert.equal(destination, expected);
    });
}
