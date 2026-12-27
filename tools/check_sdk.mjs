/** Interop probe using an existing official MCP SDK installation. No package download. */
import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { rm } from "node:fs/promises";

const [sdkRoot, launcher] = process.argv.slice(2);
if (!sdkRoot || !launcher) throw new Error("Pass SDK directory and absolute workmesh launcher");
const sdk = JSON.parse(readFileSync(join(sdkRoot, "package.json"), "utf8"));
assert.equal(sdk.name, "@modelcontextprotocol/sdk");
const load = name => import(pathToFileURL(join(resolve(sdkRoot), "dist/esm/client", name)));
const {Client} = await load("index.js");
const {StdioClientTransport} = await load("stdio.js");
const dir = mkdtempSync(join(tmpdir(), "workmesh-sdk-"));
const client = new Client({name:"workmesh-probe",version:"1.0.0"});
try {
  const env = {HOME: dir, PATH: process.env.PATH, WORKMESH_HOME: join(dir,"state")};
  const cwd=join(dir, "checkout");
  execFileSync("git",["init","-q","-b","trunk",cwd],{env});
  writeFileSync(join(cwd, "readme.md"), "Overview");
  writeFileSync(join(cwd, "tsconfig.json"), JSON.stringify({
    compilerOptions: { paths: { "@shop/*": ["./*"] } },
  }));
  writeFileSync(join(cwd, "invoice.ts"), "export interface Invoice {total:number}");
  writeFileSync(join(cwd, "panel.ts"), "import type {Invoice} from '@shop/invoice'");
  writeFileSync(join(cwd, "panel.test.ts"), "import './panel.js'");
  const transport = new StdioClientTransport({command:resolve(launcher),args:["mcp"],cwd,env});
  await client.connect(transport);
  const {tools}=await client.listTools();
  assert.equal(tools.length,8);
  const invoke = async (method,args) => {
    const result=await client.callTool({name:"workmesh_"+method,arguments:args});
    assert.equal(result.isError,false);
    return result.structuredContent;
  };
  const a=await invoke("plan",{title:"provider",alias:"Api",provide:{invoice:"v2"}});
  const b=await invoke("plan",{title:"consumer",use:{invoice:"v1"}});
  const message=await invoke("send",{actor:a.id,to:b.id,message:"Retain both versions"});
  const status=await invoke("status",{actor:b.id, topic:"overview",peer_branches:["unavailable"]});
  assert.equal(status.sessions.find(s=>s.id===a.id).alias,"Api");
  assert.deepEqual(status.references.matches,[{path:"readme.md",line:1}]);
  assert.equal(status.branch,"trunk");
  assert.equal(status.scope.reported_branches[0].evidence,"unknown");
  assert.equal(status.alerts[0].code,"contract-mismatch");
  assert.equal(status.unread,1);
  assert.equal((await invoke("inbox",{actor:b.id})).messages[0].id,message.id);
  assert((await invoke("ack",{actor:b.id,message_id:message.id})).acknowledged);
  const issue = status.alerts[0].case;
  assert.equal((await invoke("discuss",{actor:a.id,case:issue})).next,"ask");
  assert.equal((await invoke("discuss",{actor:b.id,case:issue})).next,"pending");
  const reply=await invoke("discuss",{actor:a.id,case:issue,answer:"Retain v1 while clients migrate"});
  assert.equal(reply.next,"answered");
  assert.equal((await invoke("status",{actor:b.id})).alerts[0].answer,reply.answer);
  const contested=await invoke("discuss",{actor:b.id,case:issue,concern:"Client needs another version",speaker:"Demo",channel:"mobile"});
  assert.equal(contested.next,"contested");
  assert.equal(contested.concern_origins[b.id].channel,"mobile");
  assert.equal(contested.concern_origins[b.id].speaker_evidence,"declared");
  assert.deepEqual((await invoke("impact",{paths:["readme.md"]})).levels,["docs"]);
  assert.equal((await invoke("inspect",{path:"readme.md"})).automatic_delete,false);
  const impact=await invoke("impact",{paths:["invoice.ts"],deep:true});
  assert.deepEqual(impact.consumers,["panel.ts"]);
  assert.deepEqual(impact.tests,["panel.test.ts"]);
  assert.deepEqual(impact.priority_tests,["panel.test.ts"]);
  assert.equal(impact.direct_test_count,0);
  const inspection=await invoke("inspect",{path:"invoice.ts",symbol:"Invoice",deep:true});
  assert(inspection.references.includes("panel.ts"));
  assert.equal(inspection.automatic_delete,false);
  const expanded=await invoke("status",{actor:b.id,deep:true});
  assert.equal(expanded.coverage.indexed,3);
  assert.equal(expanded.coverage.stale,false);
  console.log(JSON.stringify({sdk:sdk.version, workmesh:client.getServerVersion().version,
                              tools:tools.length, allCalled:true, sharedQuestion:true, contested:true, channel:true, peerBranches:true, topic:true, deep:true, aliasAndTest:true,
                              alert:status.alerts[0].code, delivery:"acknowledged"}));
} finally {
  await client.close();
  // Only this process's own mkdtemp directory, never the user's checkout.
  await rm(dir,{recursive:true,force:false});
}
