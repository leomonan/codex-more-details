"""
文件名: test_more_details_patch.py
描述: 离线验证新旧版本的补丁兼容性，使用模拟会话检查消息提交和状态清理。
创建日期: 2026年12月13日 02:07:45
最后更新日期: 2026年12月30日 23:13:52
"""

import os
import re
import subprocess
import unittest

import more_details_patch as patch


class CompatibilityTests(unittest.TestCase):
    def test_legacy_pending_atoms(self):
        atoms = "p=(0,a.b)(s.x,e=>null),o=(0,a.b)(s.x,e=>({renderMarkdown:!1}))"
        atoms += "".join(f",{key}=(0,a.b)(s.x,e=>[])" for key in "xyz")
        match = re.fullmatch(patch.PENDING_RE, atoms)
        self.assertEqual(match["default"], "{renderMarkdown:!1}")
        self.assertIsNone(re.search(patch.DRAFT_RE, atoms))

    def test_draft_requires_matching_prompt_selector(self):
        draft = (
            "d={attachments:[],commentAttachments:[],prompt:null,selectedTextAttachments:[]},"
            "w=(0,a.b)(e=>d),p=(0,a.c)(s.x,(e,{get:t})=>t(w,e).prompt)"
        )
        self.assertEqual(re.fullmatch(patch.DRAFT_RE, draft)["draft"], "w")
        self.assertIsNone(re.search(patch.DRAFT_RE, draft.replace("t(w,e)", "t(p,e)")))

    def test_inline_session_uses_prepared_id(self):
        source = (
            "(function(e,{projectId:t,projectName:n,preservePreviousSession:r,"
            "pageOwnerKey:i,previewSession:a}){var o;let d=context(e),c=ids.newId();"
            "ui.reset(e,0);let m=e.get(active);r||m?.conversationId===c||drop(e,m),"
            "start(e,{contextSourceThread:d,conversationId:c,hasConversation:!1,"
            "title:null}),e.set(other,null)})(e,{})"
        )
        opener, generator = patch.session_opener(source, "active")
        self.assertEqual(generator, "ids.newId")
        subprocess.run(
            [patch.node_binary()],
            input="const open="
            + opener
            + r""";
const assert=require('node:assert/strict');
const active='active',other='other',ui={reset(){}};
let dropped=0;
const drop=()=>dropped++,start=(e,s)=>e.set(active,s);
const state={active:{conversationId:'prior'},other:{}};
const store={get:k=>state[k],set:(k,v)=>state[k]=v};
open(store,{conversationId:'prepared'});
assert.equal(state.active.conversationId,'prepared');
assert.equal(state.active.contextSourceThread,null);
assert.equal(state.other,null);
open(store,{conversationId:'prepared'});
assert.equal(dropped,1);
""",
            text=True,
            check=True,
            timeout=15,
        )

    def test_installed_app(self):
        app = os.environ.get("CHATGPT_APP", patch.APP)
        resolver_versions = ("26.1218.51550", "26.1218.102019")
        versions = (
            "26.1209.22210",
            "26.1215.22330",
            "26.1215.61830",
            *resolver_versions,
        )
        version = patch.app_version(app)[0] if os.path.isdir(app) else None
        if version not in versions:
            self.skipTest("requires local resources for " + ", ".join(versions))
        chunks = patch.patched_bundles(app)
        self.assertEqual(len(chunks), 5)
        self.assertEqual(
            sum("__qcCore()?.__qcBindKeys" in s for s in chunks.values()), 3
        )
        (core,) = (s for s in chunks.values() if "function __qcStart(" in s)
        (overlay,) = (s for s in chunks.values() if "onMoreDetails:__md" in s)
        self.assertIn("readReplyAction:", overlay)
        self.assertIn("onMoreDetails:null==__md?void 0:__e=>__md(__e,", overlay)
        # Run the emitted starter with a fake store and a local send callback.
        start = core.index("function __qcCan(")
        end = core.index("var __qcKeyScopes", start)
        uses_resolver = version in resolver_versions
        code = (
            core[start:end]
            + r"""
import assert from 'node:assert/strict';
let __qcPend = [], sent = 0;
const state = {cap:{isCapable:true}, model:{slug:'demo'}, host:'local'};
const store = {get:k=>state[k], set:(k,...v)=>state[k]=v.at(-1)};
const empty = {attachments:[], commentAttachments:[], selectedTextAttachments:[], prompt:null};
state.draft=empty;
const table = {
  BO:'cap', SESSION:'session', SUBMITTING:'busy', DRAFT:'draft', EMPTYDRAFT:empty,
  THREADHOST:'host', MODELSETTINGS:'model', NEWID:()=>'chat', BUILDMESSAGES:x=>x,
  CODEXCONTEXT:(_,ctx)=>{assert.deepEqual(ctx,{threadId:'thread',hostId:'local'});return ['context']},
  OPENSESSION:(_,s)=>state.session=s, SHOW:()=>{}, MARKSTARTED:()=>{},
  SEND:(_,msg)=>{
    assert.equal(state.busy,true);
    assert.deepEqual(state.draft,{...empty,prompt:'ask'});
    assert.equal(msg.conversationId,'chat');
    assert.equal(msg.model,'demo');
    assert.equal(msg.userCompletionMessages.messageMetadata.targeted_reply,'selection');
    assert.equal(msg.userCompletionMessages.extraDeveloperInstructions[0],'context');
    assert.match(msg.userCompletionMessages.extraDeveloperInstructions[1],/source message body/);
    if (++sent===2) throw Error('offline');
  }
};
if (process.argv.includes('resolver')) {
  table.MODELSETTINGS=(get,id)=>{
    assert.equal(id,'chat');
    assert.equal(get,store.get);
    return get('model');
  };
}
function __qcN(){return table}
const input = {selectedText:' selection ', selectedMessageText:'source message body',
               sourceConversationId:'thread', prompt:'ask'};
await __qcStart(store,input);
assert.equal(state.busy,false);
assert.equal(state.draft,empty);
await assert.rejects(__qcStart(store,input),/offline/);
assert.equal(state.busy,false);
assert.equal(state.draft,empty);
// Reuse the same session with a previous native submission or a newer edit.
const previous = {...empty,attachments:[{id:'file'}],prompt:'keep'};
const newer = {...empty,prompt:'new input'};
state.draft=previous;
table.SEND=()=>{assert.equal(state.draft,previous);sent++};
await __qcStart(store,input);
assert.equal(state.draft,previous);
state.draft=empty;
table.SEND=async()=>{sent++;await Promise.resolve();state.draft=newer;throw Error('failed')};
await assert.rejects(__qcStart(store,input),/failed/);
assert.equal(state.draft,newer);
assert.equal(state.busy,false);
if (process.argv.includes('resolver')) {
  state.model=null;
  await __qcStart(store,input);
  assert.equal(sent,4);
  assert.equal(state.draft,newer);
  assert.equal(state.busy,false);
  state.model={slug:'demo'};
}
state.cap.isCapable=false;
await __qcStart(store,input);
assert.equal(sent,4);
"""
        )
        subprocess.run(
            [
                patch.node_binary(),
                "--input-type=module",
                "-",
                "resolver" if uses_resolver else "atom",
            ],
            input=code,
            text=True,
            check=True,
            timeout=15,
        )


if __name__ == "__main__":
    unittest.main()
