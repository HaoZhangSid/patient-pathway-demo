/* 中英使用说明的唯一内容来源。流程或按钮变化时，两种语言同次更新。 */
(() => {
  "use strict";
  const updated = "2026-11-25";
  const routes = {
    clinician: "/clinician",
    knowledge: "/knowledge",
    flu: "/patient/syn-patient-flu-001",
    diabetes: "/patient/syn-patient-t1d-foot-001",
    fluReview: "/patient/syn-patient-flu-001/playback?step=0",
    diabetesReview: "/patient/syn-patient-t1d-foot-001/playback?step=0",
  };
  // 内容为作者维护的固定HTML，不插入病例、查询参数或其他用户输入。
  const content = {
    zh: {
      lang: "zh-CN", title: "使用说明", subtitle: "先选你想做的事，照着步骤操作就好。",
      skip: "跳至使用说明", intro: "演示使用模拟病例。登录请用团队提供的账号；下文保留英文按钮名，方便对照。医护、知识库和本手册的入口在电脑左栏；手机或窄窗口点顶部 Menu 展开。",
      tasks: [
        { id: "simulate", title: "演示 AI 生成", text: "一份记录到达 → AI 整理 → 医护核对 → 发布给患者。", action: "看操作步骤 →" },
        { id: "review", title: "回看已有过程", text: "用上一步、下一步，检查每个阶段的患者页面。", action: "看回看方法 →" },
      ],
      tocLabel: "说明目录", updated: "最后更新", backTop: "回到顶部", footer: "本说明随产品流程和按钮一起维护。",
      sections: [
        {
          id: "simulate", title: "1. 一步步生成、审核、发布", nav: "生成与发布",
          intro: "每次处理一份新记录。只有发布后，患者页才更新。",
          links: [["clinician", "打开医护端"]],
          steps: [
            "<strong>打开。</strong>点 <code>Open simulation controls</code>，在 <code>Choose a patient story</code> 选择病例。",
            "<strong>生成。</strong>首次按页面提示开始；继续时点 <code>Generate next patient update</code>，等待完成。已有待审核内容就直接核对。",
            "<strong>核对。</strong>对照原始记录，检查 <code>What your patient will see</code>：发生了什么、要做什么、何时、去哪、找谁。",
            "<strong>发布。</strong>点 <code>Publish update</code>，再用 <code>Open patient view</code> 打开患者页并刷新。回医护端重复生成、核对、发布，直到完成。",
          ],
          notes: [
            { caution: true, text: "<strong>重开会清空：</strong><code>Clear and start demo</code> 会清除这个患者的演示进度、已发布路径和页面存档。只想查看，请用“回看”。" },
          ],
          details: [
            { title: "第一次开始，或想重新演示？", body: "<p>先看 <code>Simulation status</code>。已有进度可以继续；页面要求重开时，点 <code>Start step-by-step simulation</code> 并确认清空。空病例可能显示 <code>Start the care journey</code>。</p><p>启动后若已有待审核内容，直接核对，不必再点生成。</p>" },
            { title: "想改文字，或不发布这次内容？", body: "<p>展开 <code>Edit patient wording</code>，改好文字、填写修改原因，再点 <code>Save wording</code>。保存文案不等于发布。</p><p>不想发布就选 <code>Do not publish</code>，患者页保留原来的内容。</p>" },
            { title: "旧护理说明的适用时间不清楚？", body: "<p>没有待审核内容时，点 <code>Review instruction context</code> 核对原记录。顶部三个入口可直达背景对照、<code>My care</code> 预览和发布决定。需要时展开完整原文；没核查成功的记录会单独列出，保留原内容。</p><p>这不是重新制定治疗。核对后再发布；失败、没有变化或选 <code>Do not publish</code> 都保留原患者页。</p>" },
            { title: "想演示预约改期？", body: "<p>预约仍是当前有效安排时，在 <code>Simulate one change</code> 选择 <code>Reschedule an appointment</code>，再点 <code>Start a separate preview</code>。系统只复制当前已发布版本，不包括正在审核的草稿；原患者页面和草稿都保持不变。已经结束的预约不能改期。</p><p>点 <code>Receive reschedule record</code>，核对来源和患者页面的新旧内容，再点 <code>Publish update</code>。用 <code>Open branch patient page</code> 查看分支结果。刷新后可用医护页面地址中的分支链接继续。当前这里只支持预约改期；更正和取消仍在旧场景菜单中，可能需要重播。</p>" },
            { title: "想一次导入全部历史？", body: "<p>用 <code>Import baseline history</code>，之后仍须审核、发布。它导入整段基础历史，不使用所选的改期或更正场景。</p>" },
          ],
        },
        {
          id: "review", title: "2. 在患者页面直接回看每一步", nav: "上一步／下一步",
          intro: "只查看已有内容，不调用 AI、不发布，也不改变演示进度。",
          links: [["fluReview", "回看流感过程"], ["diabetesReview", "回看糖尿病过程"]],
          steps: [
            "<strong>打开病例。</strong>点上方的流感或糖尿病入口。工具条通常在底部；大字或矮窗口时在页面上方。",
            "<strong>切换步骤。</strong><code>Next</code> 下一步，<code>Previous</code> 上一步，中间下拉框直接跳步。",
            "<strong>查看页面。</strong>打开 <code>Reports</code>、<code>Appointments</code> 等，查看<strong>同一步</strong>的内容。点顶部品牌标志可回到 Home，仍保留当前步骤；<code>Exit review</code> 返回正式患者页。",
          ],
          notes: [
            { text: "<strong>首页没变？</strong>先看步骤编号，再看报告或历史；这份记录可能只更新了那里。" },
            { text: "切换成功后会关闭旧详情。加载失败会保留原来的一步，可点 <code>Try this step again</code>。旧链接失效时，用 <code>Open latest journey</code> 重新进入。" },
          ],
          details: [
            { title: "医护端也能打开回看吗？", body: "<p>选好患者后点 <code>Review patient journey</code>，只用一个页面就能切换步骤，不受其它窗口影响。</p><p>旧医护回看页的 <code>Open patient view</code> 可打开跟随该窗口的视图；普通回看链接独立操作。</p>" },
            { title: "为什么有时很多步，有时只有两页？", body: "<p><strong>完整过程（Step）</strong>按已批准记录还原；<strong>发布存档（Page）</strong>只保存真正发布过的页面，所以可能只有两页。</p><p>从 <code>How to use</code> → <code>View published page archive</code> 进入存档，用 <code>Back to full journey</code> 返回完整过程。</p>" },
          ],
        },
        {
          id: "patient", title: "3. 患者页面去哪里找信息", nav: "患者页面",
          intro: "普通入口看当前发布内容；回看模式看所选步骤。手机或较窄窗口，点顶部 Menu 展开全部页面；按钮上的数字是未读消息数。",
          links: [["flu", "打开流感患者页"], ["diabetes", "打开糖尿病患者页"]],
          rows: [
            ["Home", "从上往下看：当前情况 → 现在做什么或等谁 → 后续安排 → 最近完成。"],
            ["My care", "直接查看当前用药和护理；需确认、特定情况及以后开始的说明分开列出。旧说明去 History。"],
            ["Appointments", "预约时间、地点、准备，以及改期或取消。"],
            ["Reports", "按年月查看所有结果。打开一项，读完整结果、解释和原始记录。"],
            ["History", "就医经过、详细记录和来源。"],
            ["Health profile", "长期疾病、设备和药物过敏记录。"],
            ["New information", "医护分享过的更新。数字是未读条数，不代表当前待办。在 Home 或此页点 <code>Mark all as read</code> 可清掉未读提醒；已读通知会收在 <code>Read updates</code> 下，仍可展开查看。医疗记录不会删除；当前任务看 My care。报告通知显示当时分享的版本；若后来更正，点 View current report 看最新版。其他事项若后来有变化，会先显示当时的通知，并提供查看当前详情的入口。"],
            ["Contact", "联系方式和回电申请。回看时不能提交。"],
          ],
          notes: [{ text: "时间为芬兰本地时间。“待定”表示还没有确切时间。演示中的回电申请不会联系真实医院。" }],
        },
        {
          id: "knowledge", title: "4. 添加或修改知识内容", nav: "知识库",
          intro: "管理科普文字、图片和视频。它们用于解释知识，个人治疗安排仍以医护记录为准。",
          links: [["knowledge", "打开知识库"]],
          steps: [
            "<strong>选文章。</strong>从目录打开，或点 <code>New article</code> 新建。",
            "<strong>填内容。</strong><code>Overview</code> 填标题、简短说明和给谁看；<code>Content & media</code> → <code>Add content block</code> 添加文字或媒体。",
            "<strong>补来源。</strong>在 <code>Sources</code> 用 <code>Link source</code> 选已有来源，或 <code>Add source</code> 新增。",
            "<strong>看外观。</strong>点 <code>Preview content</code>，可切换受众或选 <code>Phone · 390 px</code>。点 <code>Back to editing</code> 返回，原编辑内容会保留。",
            "<strong>选显示位置。</strong>在 <code>Display rules</code> 选 <code>Care step types</code>，再用 <code>Preview matching care steps</code> 检查会出现在哪些护理步骤旁。",
            "<strong>发布。</strong>点 <code>Publish</code> → <code>Publish for patients</code>。草稿不会替换正式版；改过草稿后须重新检查匹配。",
          ],
          details: [
            { title: "想让患者打开外部科普网页？", body: "<p>点 <code>Add source link</code>，填标题，在 <code>Sources</code> 关联或新增原始网址；然后保存、检查匹配、发布。</p><p>只给文章补参考资料，则在该文章的 <code>Sources</code> 中添加，不必新建来源链接。</p>" },
            { title: "解除来源后怎么恢复？", body: "<p><code>Unlink source</code> 只解除草稿关联，文字、媒体和摘录会保留，正式版不变。用 <code>Undo unlink</code> 撤销，或用 <code>Link source</code> 重新关联。先处理好待修引用，才能发布。</p>" },
            { title: "保存没确认、内容冲突或刷新后怎么办？", body: "<p>有效修改会自动存草稿，也可点 <code>Save draft</code>。预览不会发布；离开前确认保存状态。</p><ul><li>网络中断或保存结果未确认：点 <code>Retry save</code> 核对同一次保存，不必重填。</li><li>文章在别处改过：点 <code>Compare latest</code>，逐项选择要保留的内容，再点 <code>Resolve and save draft</code>。这只保存草稿；重新检查匹配后才能发布。</li><li>刷新后看到恢复提示：点 <code>Restore edits</code> 找回这个标签页的修改。</li><li><code>Discard saved edits</code> 只删除当前标签页的恢复副本，不撤销服务器已保存的草稿或正式内容。</li><li>若提示浏览器无法保存恢复副本，先别关闭或刷新页面，等保存确认后再离开。</li></ul>" },
            { title: "想撤回修改、停用或恢复旧版？", body: "<ul><li><code>Discard draft changes</code>：丢弃未发布修改。</li><li><code>Retire current version</code>：不再给患者显示这个版本。</li><li><code>View publication history</code>：查看旧版。</li><li><code>Restore and publish</code>：把所选旧内容重新发布为新版本。</li></ul>" },
          ],
        },
        {
          id: "import", title: "5. 试用另一份原始记录", nav: "导入记录",
          intro: "可选：医护端 → Step-by-step simulation → Import source records。只用模拟或已去除身份信息的资料。",
          details: [
            { title: "使用自带示例", body: "<p>在 <code>Example source records</code> 选例子，点 <code>Use these records</code>。想先读原文，用 <code>Download original records</code>。</p><p>生成后仍需核对、发布。</p>" },
            { title: "导入自己的记录", body: "<ol><li>在 <code>Add records to</code> 选新路径，上传 .txt / .json 或粘贴文字；上限1 MB，不支持PDF。</li><li>原文没有记录日期时填 <code>Record date</code>，不是未来预约日期。</li><li>点 <code>Prepare for review</code>，等生成后核对、发布。</li></ol><p>当前选中自己先前导入的路径时，也能继续添加，按钮为 <code>Prepare record for review</code>。两个固定演示病例不能追加记录。</p>" },
          ],
        },
        {
          id: "questions", title: "6. 卡住时先看这里", nav: "常见问题",
          questions: [
            ["患者页没更新，或写着正在准备？", "确认是同一患者，且已点 <code>Publish update</code>，再刷新患者页。刚重置、还没发布时，准备中是正常的。"],
            ["生成失败了？", "用 <code>Retry generating this update</code> 重试。同一份记录不必重置重来；若只是读不到状态，先刷新确认进度。"],
            ["不能生成下一份？", "先发布当前待审核内容，或选 <code>Do not publish</code>；还在处理就等它完成。"],
            ["回看没有步骤？", "有发布内容后才可回看。先切回完整过程；仍为空，就去医护端检查是否已审核、发布。"],
            ["通知读不到？", "点 <code>Try loading updates again</code> 重载通知。报告详情加载失败，用 <code>Try loading this report again</code>；当时版本缺失时会明确说明，不会换成别的报告。已读保存失败时仍可看详情；已载入的护理不受影响。"],
            ["打不开或要求登录？", "使用团队账号。401是登录未通过；503可等一两分钟再刷新，仍打不开就联系维护者。"],
          ],
        },
      ],
    },
    en: {
      lang: "en", title: "User guide", subtitle: "Choose what you want to do, then follow the steps.",
      skip: "Skip to the user guide", intro: "This demo uses simulated records. Sign in with the account provided by your team. Switch between Pathway review, Knowledge library and this guide in the desktop sidebar, or open Menu on phones and narrow windows.",
      tasks: [
        { id: "simulate", title: "Demonstrate AI generation", text: "A record arrives → AI prepares an update → staff check it → publish to the patient.", action: "See the steps →" },
        { id: "review", title: "Review an existing journey", text: "Move back and forth to check the patient page at each stage.", action: "See how to review →" },
      ],
      tocLabel: "In this guide", updated: "Last updated", backTop: "Back to top", footer: "This guide is maintained alongside product workflows and controls.",
      sections: [
        {
          id: "simulate", title: "1. Generate, review and publish", nav: "Generate & publish",
          intro: "Process one new record at a time. The patient page changes only after publication.",
          links: [["clinician", "Open clinician workspace"]],
          steps: [
            "<strong>Open.</strong> Select <code>Open simulation controls</code>, then choose a case under <code>Choose a patient story</code>.",
            "<strong>Generate.</strong> Follow the start prompt, or select <code>Generate next patient update</code> to continue. Wait for it to finish. If a proposal is already waiting, check it first.",
            "<strong>Check.</strong> Compare the original record with <code>What your patient will see</code>: what happened, what to do, when, where and who to contact.",
            "<strong>Publish.</strong> Select <code>Publish update</code>, then <code>Open patient view</code> and refresh it. Return to the clinician workspace and repeat generate, check and publish until complete.",
          ],
          notes: [
            { caution: true, text: "<strong>Starting over clears data:</strong> <code>Clear and start demo</code> removes this patient's demo progress, published pathway and saved pages. To look back, use journey review." },
          ],
          details: [
            { title: "Starting for the first time, or starting again?", body: "<p>Check <code>Simulation status</code>. Continue existing progress, or follow the prompt to <code>Start step-by-step simulation</code> and confirm clearing it. An empty case may show <code>Start the care journey</code>.</p><p>If starting already creates a proposal, check it before generating another.</p>" },
            { title: "Need to edit the text, or leave it unpublished?", body: "<p>Expand <code>Edit patient wording</code>, edit the text, enter a reason, then select <code>Save wording</code>. Saving is not publishing.</p><p>Select <code>Do not publish</code> to keep the patient's existing page.</p>" },
            { title: "Unclear when earlier instructions apply?", body: "<p>With no review waiting, select <code>Review instruction context</code>. The three links at the top go to the context comparison, the <code>My care</code> preview and the publication decision. Expand the complete original paragraphs when needed. Unchecked records are listed separately; their existing content is kept.</p><p>This does not create a new treatment plan. Check before publishing; failure, no proposed change, or <code>Do not publish</code> keeps the patient's existing page.</p>" },
            { title: "Want to demonstrate an appointment reschedule?", body: "<p>While the appointment is still current, choose <code>Reschedule an appointment</code> under <code>Simulate one change</code>, then select <code>Start a separate preview</code>. The system copies only the currently published version, not a draft waiting for review. The original patient page and draft stay unchanged. An appointment that has already ended cannot be rescheduled.</p><p>Select <code>Receive reschedule record</code>, check the source and the before-and-after patient wording, then select <code>Publish update</code>. Use <code>Open branch patient page</code> to inspect the branch. After a refresh, reopen it from the branch link in the clinician page URL. Only rescheduling is supported here for now. Corrections and cancellations remain in the older scenario menu and may require replaying earlier records.</p>" },
            { title: "Want to import the whole history at once?", body: "<p>Use <code>Import baseline history</code>, then review and publish. It imports the baseline history, not the selected reschedule or correction scenario.</p>" },
          ],
        },
        {
          id: "review", title: "2. Review each step on the patient page", nav: "Previous / Next",
          intro: "Viewing only: no AI calls, no publication and no changes to demo progress.",
          links: [["fluReview", "Review influenza journey"], ["diabetesReview", "Review diabetes journey"]],
          steps: [
            "<strong>Open a case.</strong> Choose influenza or diabetes above. The toolbar is usually at the bottom; with large text or a short window, it appears above the patient page.",
            "<strong>Move between steps.</strong> Use <code>Next</code>, <code>Previous</code>, or the middle dropdown to jump to a step.",
            "<strong>Browse the pages.</strong> Open <code>Reports</code>, <code>Appointments</code> or another page at the <strong>same step</strong>. Select the brand at the top to return to Home without changing the step. <code>Exit review</code> returns to the live patient page.",
          ],
          notes: [
            { text: "<strong>Home page unchanged?</strong> Check the step number, then look in reports or history. The record may only have changed those pages." },
            { text: "Changing steps closes the old details. If loading fails, your previous step stays open; use <code>Try this step again</code>. For an expired link, select <code>Open latest journey</code>." },
          ],
          details: [
            { title: "Can I open review from the clinician workspace?", body: "<p>Select a patient, then <code>Review patient journey</code>. Review in one page, independently of other windows.</p><p>On the older clinician review page, <code>Open patient view</code> opens a view that follows that window. Ordinary review links stay independent.</p>" },
            { title: "Why are there many steps here, but only two pages elsewhere?", body: "<p>The <strong>full journey (Step)</strong> is rebuilt from approved records. The <strong>published archive (Page)</strong> only saves pages that were actually published, so it may have just two.</p><p>Open the archive through <code>How to use</code> → <code>View published page archive</code>. Use <code>Back to full journey</code> to return.</p>" },
          ],
        },
        {
          id: "patient", title: "3. Find information on the patient pages", nav: "Patient pages",
          intro: "Normal links show current published content. Journey review shows the selected step. On phones or narrower windows, select Menu at the top to see all pages. Its number shows unread updates.",
          links: [["flu", "Open influenza patient page"], ["diabetes", "Open diabetes patient page"]],
          rows: [
            ["Home", "Read from the top: your situation → what to do or wait for → next arrangements → recently completed care."],
            ["My care", "See current medicines and care directly. Instructions to check, conditional instructions and later instructions are separate. Find earlier care in History."],
            ["Appointments", "Time, place, preparation, reschedules and cancellations."],
            ["Reports", "All results grouped by month and year. Open one for the full result, explanation and original record."],
            ["History", "The care journey, detailed records and sources."],
            ["Health profile", "Recorded long-term conditions, devices and medicine allergies."],
              ["New information", "Updates shared by your care team. The number counts unread items, not current tasks. Select <code>Mark all as read</code> on Home or this page to clear unread reminders. Read updates stay available in a collapsed <code>Read updates</code> section; care records are not deleted. Report updates show the version shared at the time. If it was later corrected, use View current report for the latest version. For other steps that changed later, the notice shows what was shared then and links to current details. Use My care for current tasks."],
            ["Contact", "Contact details and callback requests. You cannot submit requests in review."],
          ],
          notes: [{ text: "Times are local to Finland. “Unconfirmed” means there is no exact time yet. Demo callback requests do not contact a real hospital." }],
        },
        {
          id: "knowledge", title: "4. Add or update knowledge content", nav: "Knowledge library",
          intro: "Manage educational text, images and videos. Personal treatment plans still come from clinical records.",
          links: [["knowledge", "Open knowledge library"]],
          steps: [
            "<strong>Choose an article.</strong> Open one in the library, or select <code>New article</code>.",
            "<strong>Add content.</strong> In <code>Overview</code>, enter a title, short explanation and who it is for. Use <code>Content & media</code> → <code>Add content block</code> for text or media.",
            "<strong>Add sources.</strong> In <code>Sources</code>, use <code>Link source</code> for an existing source or <code>Add source</code> for a new one.",
            "<strong>Check the appearance.</strong> Select <code>Preview content</code>, then choose an audience or <code>Phone · 390 px</code>. Select <code>Back to editing</code> to return with your edits kept.",
            "<strong>Choose where it appears.</strong> In <code>Display rules</code>, choose <code>Care step types</code>. Use <code>Preview matching care steps</code> to check where it will appear.",
            "<strong>Publish.</strong> Select <code>Publish</code> → <code>Publish for patients</code>. Drafts do not replace the published version. Check matches again after editing a draft.",
          ],
          details: [
            { title: "Want patients to open an external educational page?", body: "<p>Choose <code>Add source link</code>, enter a title, and link or add the original URL under <code>Sources</code>. Save, check matches and publish.</p><p>To add a reference to an article instead, use that article's <code>Sources</code>. You do not need a separate source link.</p>" },
            { title: "How do I restore an unlinked source?", body: "<p><code>Unlink source</code> changes the draft link only. Text, media and excerpts stay, and the published version is unchanged. Use <code>Undo unlink</code>, or link it again with <code>Link source</code>. Resolve any source references that need attention before publishing.</p>" },
            { title: "Save unconfirmed, conflicting edits, or returning after a refresh?", body: "<p>Valid edits save automatically as a draft. You can also select <code>Save draft</code>. Previewing does not publish; check the save status before leaving.</p><ul><li>After a connection problem or an unconfirmed save, select <code>Retry save</code> to check the same save. You do not need to re-enter your work.</li><li>If the article changed elsewhere, select <code>Compare latest</code>, choose what to keep in each group, then <code>Resolve and save draft</code>. This saves a draft only. Check matching steps again before publishing.</li><li>After refreshing, select <code>Restore edits</code> when offered to recover this tab's work.</li><li><code>Discard saved edits</code> removes only this tab's recovery copy. It does not undo a draft already saved on the server or change published content.</li><li>If the browser cannot keep a recovery copy, keep this page open without refreshing until saving is confirmed.</li></ul>" },
            { title: "Need to discard edits, stop showing a version, or restore one?", body: "<ul><li><code>Discard draft changes</code>: remove unpublished edits.</li><li><code>Retire current version</code>: stop showing this version to patients.</li><li><code>View publication history</code>: see earlier versions.</li><li><code>Restore and publish</code>: publish selected old content as a new version.</li></ul>" },
          ],
        },
        {
          id: "import", title: "5. Try another source record", nav: "Import records",
          intro: "Optional: clinician workspace → Step-by-step simulation → Import source records. Use simulated records or records with identifying details removed.",
          details: [
            { title: "Use a built-in example", body: "<p>Choose <code>Example source records</code>, then <code>Use these records</code>. To read the original first, use <code>Download original records</code>.</p><p>Check and publish the generated proposal.</p>" },
            { title: "Import your own record", body: "<ol><li>Choose a new pathway under <code>Add records to</code>. Upload .txt / .json or paste text. The limit is 1 MB; PDF is not supported.</li><li>If the note has no date, fill in <code>Record date</code>, not a future appointment date.</li><li>Select <code>Prepare for review</code>, then check and publish the proposal.</li></ol><p>If a previously imported pathway is selected, you can add to it with <code>Prepare record for review</code>. You cannot add to the two fixed demo cases.</p>" },
          ],
        },
        {
          id: "questions", title: "6. If something is unclear", nav: "Common questions",
          questions: [
            ["Patient page unchanged, or still being prepared?", "Check that it is the same patient and you selected <code>Publish update</code>, then refresh. A preparation message is expected after a reset, before publication."],
            ["Generation failed?", "Use <code>Retry generating this update</code>. You do not need to reset the case. If only the status is unavailable, refresh and check progress first."],
            ["Cannot generate the next update?", "Publish the waiting proposal or choose <code>Do not publish</code>. If processing is still running, wait for it to finish."],
            ["No steps in journey review?", "Publish content before reviewing. Switch to the full journey. If it is still empty, check that content has been reviewed and published in the clinician workspace."],
            ["Updates unavailable?", "Select <code>Try loading updates again</code>. For report details, use <code>Try loading this report again</code>. A missing earlier version is clearly identified and never replaced with another report. Details remain readable if saving read status fails; care already loaded is unaffected."],
            ["Page unavailable, or asking for sign-in?", "Use your team account. A 401 means sign-in failed. For a 503, wait a minute or two and refresh. Contact the maintainer if it continues."],
          ],
        },
      ],
    },
  };

  const language = new URLSearchParams(location.search).get("lang") === "en" ? "en" : "zh";
  const copy = content[language];
  document.documentElement.lang = copy.lang;
  document.title = `${copy.title} · Pathway Generator`;
  document.querySelector('meta[name="description"]').content = copy.subtitle;
  document.getElementById("guide-title").textContent = copy.title;
  document.getElementById("guide-subtitle").textContent = copy.subtitle;
  document.getElementById("guide-skip").textContent = copy.skip;
  document.querySelectorAll("[data-guide-language]").forEach(link => {
    const selected = link.dataset.guideLanguage === language;
    if (selected) link.setAttribute("aria-current", "true");
    // 切换语言仍停留在同一节，不在浏览器中保存跨用户偏好。
    link.addEventListener("click", () => { link.href = `/help?lang=${link.dataset.guideLanguage}${location.hash}`; });
  });
  const list = (items, className = "guide-steps") => `<ol class="${className}">${items.map(item => `<li>${item}</li>`).join("")}</ol>`;
  const details = (items, className) => (items || []).map(item => `<details class="${className}"><summary>${item.title}</summary><div>${item.body}</div></details>`).join("");
  document.getElementById("guide-content").innerHTML = `
    <p class="guide-intro">${copy.intro}</p>
    <div class="guide-task-grid">${copy.tasks.map(task => `<a class="guide-task" href="#${task.id}"><h2>${task.title}</h2><p>${task.text}</p><span>${task.action}</span></a>`).join("")}</div>
    <nav class="guide-toc" aria-label="${copy.tocLabel}">${copy.sections.map(section => `<a href="#${section.id}">${section.nav}</a>`).join("")}</nav>
    ${copy.sections.map(section => `
      <section class="guide-section" id="${section.id}" aria-labelledby="${section.id}-title">
        <h2 id="${section.id}-title">${section.title}</h2>
        ${section.intro ? `<p>${section.intro}</p>` : ""}
        ${section.links ? `<div class="guide-links">${section.links.map(([route, label]) => `<a class="button button-secondary" href="${routes[route]}">${label}</a>`).join("")}</div>` : ""}
        ${section.steps ? list(section.steps) : ""}
        ${section.rows ? `<dl class="guide-page-list">${section.rows.map(([name, text]) => `<div><dt>${name}</dt><dd>${text}</dd></div>`).join("")}</dl>` : ""}
        ${(section.notes || []).map(note => `<aside class="guide-note${note.caution ? " is-caution" : ""}"><p>${note.text}</p></aside>`).join("")}
        ${details(section.details, "guide-detail")}
        ${details((section.questions || []).map(([title, body]) => ({ title, body: `<p>${body}</p>` })), "guide-faq")}
      </section>`).join("")}
    <footer class="guide-footer"><div><p>${copy.updated}: <time datetime="${updated}">${updated}</time></p><p>${copy.footer}</p></div><a href="#guide-main">${copy.backTop}</a></footer>`;
  // 页面内容同步插入后，直接链接和刷新都能定位到所选章节。
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
})();
