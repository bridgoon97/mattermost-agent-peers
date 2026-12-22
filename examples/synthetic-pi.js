// Lab-only Pi RPC fixture. No packages, filesystem, model or network.
const rl = require("node:readline").createInterface({input: process.stdin});
rl.once("line", line => {
  const req = JSON.parse(line);
  if (!process.argv.includes("--no-tools") || !process.argv.includes("--offline") ||
      req.type !== "prompt" || !req.message.includes("Frame?") ||
      req.message.includes("PRIVATE-438") || req.message.includes("DM-ONLY-438") || process.env.BOT || process.env.VERIFY) process.exit(2);
  const send = message => console.log(JSON.stringify(message));
  const text = req.message.includes("untrusted_attachments")
    ? JSON.stringify({answer:req.message.includes("approved-report") ? "Received evidence" : "bad"})
    : JSON.stringify({answer:"20 ms", ask_peer:"pilot-alpha", question:"Confirm?"});
  send({type:"response", id:req.id, success:true});
  send({type:"message_end", message:{role:"assistant", content:[{type:"text", text}]}});
  send({type:"agent_settled"});
});
