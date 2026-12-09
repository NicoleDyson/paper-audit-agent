use runtime::{ApiClient, ApiRequest, AssistantEvent, ConversationRuntime, PermissionMode,
    PermissionPolicy, RuntimeError, Session, ToolError, ToolExecutor};
use serde_json::{json, Value};
use std::{cell::RefCell, io::{self, BufRead, Write}, rc::Rc};

fn receive() -> Result<Value, String> {
    let mut line = String::new();
    if io::stdin().lock().read_line(&mut line).map_err(|e| e.to_string())? == 0 {
        return Err("controller disconnected".into());
    }
    serde_json::from_str(&line).map_err(|e| e.to_string())
}
fn send(message: &Value) -> Result<(), String> {
    let mut out = io::stdout().lock();
    writeln!(out, "{message}").and_then(|_| out.flush()).map_err(|e| e.to_string())
}

#[derive(Default)]
struct State { found: Option<Value>, result: Option<Value>, actions: Vec<String> }
struct Policy { state: Rc<RefCell<State>>, external: bool }
impl ApiClient for Policy {
    fn stream(&mut self, _: ApiRequest) -> Result<Vec<AssistantEvent>, RuntimeError> {
        let state = self.state.borrow();
        if state.result.is_some() {
            return Ok(vec![AssistantEvent::TextDelta("Audit complete.".into()), AssistantEvent::MessageStop]);
        }
        let (name, args) = if let Some(found) = &state.found {
            let action = if self.external {
                send(&json!({"type":"plan","observation":found})).map_err(RuntimeError::new)?;
                receive().map_err(RuntimeError::new)?
            } else if found["requires_choice"] == true {
                json!({"action":"ask_author"})
            } else { json!({"action":"verify_stats"}) };
            let action = action["action"].as_str().unwrap_or("");
            if !matches!(action, "ask_author" | "verify_stats") ||
                ((action == "ask_author") != (found["requires_choice"] == true)) {
                return Err(RuntimeError::new("planner proposed an action inconsistent with the evidence/author selection"));
            }
            (action.to_owned(), json!({}))
        } else { ("find_evidence".into(), json!({})) };
        Ok(vec![AssistantEvent::ToolUse { id: format!("audit-{}", state.actions.len()+1), name,
                  input: args.to_string() }, AssistantEvent::MessageStop])
    }
}
struct AuditTools(Rc<RefCell<State>>);
impl ToolExecutor for AuditTools {
    fn execute(&mut self, name: &str, _: &str) -> Result<String, ToolError> {
        if !matches!(name, "find_evidence" | "verify_stats" | "ask_author") {
            return Err(ToolError::new("tool outside audit scope"));
        }
        send(&json!({"type":"tool","name":name})).map_err(ToolError::new)?;
        let reply = receive().map_err(ToolError::new)?;
        let obj = reply.get("data").ok_or_else(||ToolError::new("invalid controller response"))?;
        let mut s = self.0.borrow_mut();
        s.actions.push(name.to_string());
        if name == "find_evidence" { s.found = Some(obj.clone()); } else { s.result = Some(obj.clone()); }
        Ok(obj.to_string())
    }
}
fn run() -> Result<(), String> {
    let init = receive()?;
    let external = match init["policy"].as_str() {
        Some("rules") => false, Some("model") => true, _ => return Err("unknown policy".into()),
    };
    let state = Rc::new(RefCell::new(State::default()));
    let mut permissions = PermissionPolicy::new(PermissionMode::ReadOnly);
    for tool in ["find_evidence", "ask_author", "verify_stats"] {
        permissions = permissions.with_tool_requirement(tool, PermissionMode::ReadOnly);
    }
    let mut agent = ConversationRuntime::new(Session::new(), Policy{state:state.clone(), external},
        AuditTools(state.clone()), permissions,
        vec!["Audit one paper claim using only the registered evidence tools. Ask the author if ambiguous.".into()])
        .with_max_iterations(3).with_auto_compaction_enabled(false);
    let summary = agent.run_turn("Audit the authorized claim", None).map_err(|e|e.to_string())?;
    let s = state.borrow();
    if s.result.is_none() { return Err("audit ended without a tool result".into()); }
    send(&json!({"type":"done", "runtime":"ARIS ConversationRuntime", "iterations":summary.iterations,
        "actions":s.actions, "result":s.result}))
}
fn main() {
    if let Err(e) = run() { eprintln!("paper-audit: {e}"); std::process::exit(1); }
}
