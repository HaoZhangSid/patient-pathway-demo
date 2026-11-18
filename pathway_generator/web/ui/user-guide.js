/* 中英使用说明的唯一内容来源。流程或按钮变化时，两种语言同次更新。 */
(() => {
  "use strict";
  const updated = "2026-11-18";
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
      skip: "跳至使用说明", intro: "这是一个使用模拟病例的产品演示。页面里的按钮是英文，下面会把按钮原名和中文解释放在一起。首次打开若要求登录，请使用团队提供的演示账号。",
      tasks: [
        { id: "simulate", title: "一步步生成新内容", text: "模拟记录陆续到达：让 AI 整理，医护检查，再发布给患者。会改变当前演示进度。", action: "查看生成与发布步骤 →" },
        { id: "review", title: "回看每一步患者看到什么", text: "直接切换已有过程的上一步、下一步。只查看，不调用 AI，也不改变当前演示进度。", action: "查看回看方法 →" },
      ],
      tocLabel: "说明目录", updated: "最后更新", backTop: "回到顶部", footer: "本说明随产品流程和按钮一起维护。",
      sections: [
        {
          id: "simulate", title: "1. 一步步生成、审核、发布", nav: "生成与发布",
          intro: "适合演示：一份新记录到了，系统怎样整理，患者页面怎样更新。",
          links: [["clinician", "打开医护端"]],
          steps: [
            "点击 <code>Open step-by-step simulation</code>（打开逐步模拟）。在展开的区域，用 <code>Choose a patient story</code> 选择流感或 1 型糖尿病。它们是两个不同患者。",
            "先看 <code>Simulation status</code>（模拟进度）。若已有逐步进度，可以接着做；若页面引导重新开始，按提示点击 <code>Start step-by-step simulation</code>。只有想清空重做时，才确认 <code>Clear and start demo</code>。",
            "点击 <code>Generate next patient update</code>（生成下一次患者更新），等处理结束。空病例的按钮可能显示 <code>Start the care journey</code>。启动新演示时可能已经读入第一份记录；有待审核内容，就先审核。",
            "核对来源记录和 <code>What your patient will see</code>（患者将看到的内容）。重点看：发生了什么、患者要做什么、时间、地点和联系方。需要改文字时，展开 <code>Edit patient wording</code>，修改后填写必填的修改原因，再点 <code>Save wording</code>（保存文案）。",
            "确认无误后点 <code>Publish update</code>（发布更新）。再点 <code>Open patient view</code>（打开患者页），刷新并检查结果。不想发布就选 <code>Do not publish</code>，患者继续看到原来的内容。",
            "回到医护端，继续生成下一次更新。每次都按“生成 → 检查 → 发布”的顺序走，直到当前模拟显示完成。",
          ],
          notes: [
            { caution: true, text: "<strong>重新开始会清空什么？</strong> <code>Clear and start demo</code> 会清除所选患者当前的模拟进度、已发布路径和发布页面存档。只是想回看，请用下面的“回看”入口。" },
            { text: "只有发布后，正式患者页才会更新。保存文案、查看来源和预览都不等于发布。一次来源记录可以包含多件事，不是一个按钮只生成一张卡片。" },
          ],
          details: [
            { title: "想演示改期、更正或取消？", body: "<ol><li>打开 <code>Change scenario or import history</code>，在 <code>Prepare another demo</code> 中选场景。</li><li>看清提示后，点击开始按钮。仅选择选项不会切换当前演示。</li><li>若提示必须重播前面的记录，按上面的方法逐条生成、审核和发布，直到变化发生；不要把第一份提案当成更正结果。</li></ol><p>不同病例提供的场景不同。需要清空重来时，页面会先要求确认。</p>" },
            { title: "想一次导入全部历史？", body: "<p><code>Import baseline history</code> 会导入基础病例的整段历史，之后仍须审核、发布。它不会逐步演示，也不会使用下拉框里选中的变化场景。</p>" },
          ],
        },
        {
          id: "review", title: "2. 在患者页面直接回看每一步", nav: "上一步／下一步",
          intro: "适合演示或人工检查已有内容。不需要同时操作医护页和患者页，也没有自动播放。",
          links: [["fluReview", "回看流感过程"], ["diabetesReview", "回看糖尿病过程"]],
          steps: [
            "点击上方一个回看入口；也可以在医护端选好患者后，点 <code>Open full patient journey</code>。",
            "用底部工具条的 <code>Next</code> 看下一步，<code>Previous</code> 回上一步。中间下拉框可以直接选择某一步；步骤编号和标题会一起变化。",
            "切到上方 <code>Reports</code>、<code>Appointments</code>、<code>History</code> 等页面，查看<strong>同一步</strong>的不同内容，步骤不会重置。",
            "点 <code>How to use</code> 看简短帮助。点 <code>Exit review</code> 离开回看，回到当前正式患者页。",
          ],
          notes: [
            { text: "<strong>点了 Next，首页好像没变？</strong> 有些记录只更新报告、历史或详情，没有改变首页。工具条会提示本页没有可见变化；先核对步骤编号，再打开相关页面查看。" },
          ],
          details: [
            { title: "为什么有时是很多步，有时只有两页？", body: "<p><strong>完整过程（Step）</strong>是根据已批准记录还原的每一步，不代表当时每一步都真正发布过。</p><p><strong>发布页面存档（Page）</strong>只包含实际保存过的发布页面，所以数量可能少。可从 <code>How to use</code> → <code>View published page archive</code> 进入；用 <code>Back to full journey</code> 返回完整过程。</p><p>这两种回看都不会调用 AI、发布内容或清空病例。想重新生成，请用第 1 节的逐步模拟。</p>" },
          ],
        },
        {
          id: "patient", title: "3. 患者页面去哪里找信息", nav: "患者页面",
          intro: "以下入口显示当前正式发布的内容。回看模式下，同一套页面显示所选步骤的内容。",
          links: [["flu", "打开流感患者页"], ["diabetes", "打开糖尿病患者页"]],
          rows: [
            ["Home", "先看这里：目前情况、现在该做什么或等谁、下一安排。"],
            ["My care", "当前护理、用药和相关说明。"],
            ["Appointments", "预约时间、地点、准备，以及改期或取消后的有效安排。"],
            ["Reports", "检查结果、报告状态和是否已有解释。"],
            ["History", "按记录顺序回顾就医经过，打开详细内容和来源。"],
            ["Health profile", "已记录的长期疾病、当前设备和药物过敏情况。"],
            ["New information", "查看新发布了什么，点消息跳到对应内容。数字表示未读条数。"],
            ["Contact", "记录中的联系方式，以及可用的回电申请入口。回看模式不能提交申请。"],
          ],
          notes: [{ text: "所有时间按芬兰本地时间显示。如果原记录只有月份或写着“待定”，页面不会补造具体时间。这里的回电申请只是产品演示，不会联系真实医院。" }],
        },
        {
          id: "knowledge", title: "4. 添加或修改知识内容", nav: "知识库",
          intro: "用于管理一般健康知识、照护说明、图片和视频。患者自己的治疗安排仍以病例中医护给出的方案为准。",
          links: [["knowledge", "打开知识库"]],
          steps: [
            "在目录中搜索并选择文章，或点 <code>New article</code>（新建文章）。",
            "在 <code>Overview</code> 填标题、简短说明和受众。在 <code>Content & media</code> 点 <code>Add content block</code>，添加文字、图片、视频、音频或来源链接。",
            "在 <code>Sources</code> 里用 <code>Link source</code> 关联已有来源，或用 <code>Add source</code> 添加来源信息。",
            "点击 <code>Save draft</code>（保存草稿）。用 <code>Preview content</code> 看真实内容排版，可切到 <code>Phone · 390 px</code> 检查手机显示。",
            "在 <code>Display rules</code> 选择适用的 <code>Care step types</code>，再点 <code>Preview matching care steps</code>，确认它会出现在合适的护理事项旁。修改草稿后重新检查匹配。",
            "确认后点 <code>Publish</code>，再点 <code>Publish for patients</code>。正式版才会供患者页面使用；保存草稿或预览不会替换正式版。",
          ],
          details: [
            { title: "想让患者直接打开外部科普网页？", body: "<p>点 <code>Add source link</code>，填写标题，在 <code>Sources</code> 中关联或添加带原始网址的来源。之后同样需要保存草稿、检查显示规则和匹配、发布。发布后，患者可以在匹配的护理事项旁打开原始网页。</p><p>如果只是给一篇文章补充参考资料，则在那篇文章的 <code>Sources</code> 中用 <code>Link source</code> 或 <code>Add source</code>。</p>" },
            { title: "发错了或不再使用，怎么办？", body: "<p><code>View publication history</code> 查看已发布版本；<code>Restore and publish</code> 将选中的旧内容作为一个新版本发布。<code>Retire current version</code> 停用当前正式版。<code>Discard draft changes</code> 只丢弃未发布的修改。操作前先读确认提示。</p>" },
          ],
        },
        {
          id: "import", title: "5. 试用另一份原始记录", nav: "导入记录",
          intro: "这是可选功能。先把两个演示病例的操作弄明白，再试这一项。只使用模拟或已去除身份信息的资料。",
          steps: [
            "在医护端打开 <code>Step-by-step simulation</code> → <code>Import source records</code>。",
            "用内置例子：选择 <code>Example source records</code>，点 <code>Use these records</code>。也可以用 <code>Download original records</code> 先读原文。",
            "用自己的记录：在 <code>Add records to</code> 中选新患者路径；如果当前选中的是之前自己导入的路径，也可以继续添加。不能向两个固定演示病例追加记录。上传 .txt / .json 文件，或粘贴原始文字。文件上限 1 MB，目前不支持 PDF。",
            "原文没有记录日期时，填写 <code>Record date</code>，这里填记录发生的日期，不是未来预约日期。点 <code>Prepare for review</code>（追加时为 <code>Prepare record for review</code>），等提案准备好，再审核、发布。",
          ],
          notes: [{ text: "导入和 AI 整理不保证内容都正确。仍需核对来源；不能把预览中的提案当成已经发布给患者的信息。" }],
        },
        {
          id: "questions", title: "6. 卡住时先看这里", nav: "常见问题",
          questions: [
            ["患者页为什么还是旧的，或者写着正在准备？", "先看医护端是否还有待审核内容。只有点击 <code>Publish update</code> 才会分享给患者；发布后再刷新患者页。确认打开的是同一位患者。重置后的患者页暂时没有已发布路径是正常的。"],
            ["生成失败了，怎么办？", "保留当前页面，按提示用 <code>Retry generating this update</code> 重试同一份记录。如果只是暂时读不到状态，先刷新再确认进度；不要连点生成或直接重置。已发布内容不会因为一个新提案失败而自动被清空。"],
            ["为什么不能直接生成下一份？", "先完成当前待审核提案：发布，或选 <code>Do not publish</code>。还有处理中任务时，等它完成再继续。"],
            ["回看为什么没有步骤？", "可能还没有可用的已批准记录，或你正在查看空的发布存档。先试完整过程；如果仍没有步骤，回医护端检查是否已有审核通过的内容。"],
            ["页面打不开或要求登录？", "使用团队提供的演示账号。401 表示登录未通过；503 通常表示服务正在启动或暂时不可用，等一两分钟再刷新，仍不行就联系项目维护者。"],
            ["我要给同事演示，先用哪个？", "只想展示和检查页面：用第 2 节的回看。想展示 AI 真正处理新资料：用第 1 节的逐步模拟。同一个患者的模拟进度是共享的，清空或发布前先和正在演示的队友打个招呼。"],
          ],
        },
      ],
    },
    en: {
      lang: "en", title: "User guide", subtitle: "Choose what you want to do, then follow the steps.",
      skip: "Skip to the user guide", intro: "This is a product demo with simulated patient records. If a sign-in prompt appears, use the demo account provided by your team.",
      tasks: [
        { id: "simulate", title: "Generate a new update, step by step", text: "Simulate records arriving over time: AI prepares an update, staff review it, then publish it. This changes the current demo progress.", action: "See how to generate and publish →" },
        { id: "review", title: "Check the patient view at each step", text: "Move back and forth through an existing journey. Viewing only: no AI calls and no changes to the current demo progress.", action: "See how to review a journey →" },
      ],
      tocLabel: "In this guide", updated: "Last updated", backTop: "Back to top", footer: "This guide is maintained alongside product workflows and controls.",
      sections: [
        {
          id: "simulate", title: "1. Generate, review and publish", nav: "Generate & publish",
          intro: "Use this to demonstrate how a new record becomes an update on the patient page.",
          links: [["clinician", "Open clinician workspace"]],
          steps: [
            "Select <code>Open step-by-step simulation</code>. In the expanded controls, use <code>Choose a patient story</code> to select influenza or type 1 diabetes. These are two different patients.",
            "Read <code>Simulation status</code> first. Continue an existing step-by-step run, or follow the prompt to <code>Start step-by-step simulation</code>. Confirm <code>Clear and start demo</code> only if you want to clear the current run and start again.",
            "Select <code>Generate next patient update</code> and wait for processing to finish. An empty case may show <code>Start the care journey</code> instead. Starting a new demo may already receive its first record; review any pending proposal before continuing.",
            "Compare the source record with <code>What your patient will see</code>. Check what happened, what the patient should do, and the time, place and contact. To edit, expand <code>Edit patient wording</code>, change the text, enter the required reason, and select <code>Save wording</code>.",
            "When ready, select <code>Publish update</code>. Use <code>Open patient view</code>, refresh it, and check the result. Choose <code>Do not publish</code> to keep the patient's existing page instead.",
            "Return to the clinician workspace for the next update. Repeat “generate → review → publish” until the current simulation shows it is complete.",
          ],
          notes: [
            { caution: true, text: "<strong>What does starting over remove?</strong> <code>Clear and start demo</code> clears the selected patient's current demo progress, published pathway and saved published pages. If you only want to look back, use journey review below." },
            { text: "The live patient page changes only after publication. Saving wording, reading a source and previewing a proposal are not publication. One source record can contain several care facts and produce more than one card." },
          ],
          details: [
            { title: "Want to try a reschedule, correction or cancellation?", body: "<ol><li>Open <code>Change scenario or import history</code> and choose an option under <code>Prepare another demo</code>.</li><li>Read the prompt, then select the start button. Selecting an option alone does not switch the demo.</li><li>If earlier records must be replayed, generate, review and publish them in order until the change arrives. The first proposal is not necessarily the change itself.</li></ol><p>Available scenarios differ by patient. The page asks for confirmation before clearing an existing run.</p>" },
            { title: "Want to import the whole history at once?", body: "<p><code>Import baseline history</code> imports the complete baseline history for review and publication. It does not demonstrate records arriving one at a time, and it does not use the selected change scenario.</p>" },
          ],
        },
        {
          id: "review", title: "2. Review each step on the patient page", nav: "Previous / Next",
          intro: "Use this to demonstrate or inspect existing content. One page is enough; you do not need a separate control window. There is no autoplay.",
          links: [["fluReview", "Review influenza journey"], ["diabetesReview", "Review diabetes journey"]],
          steps: [
            "Open either review link above. Or select a patient in the clinician workspace and choose <code>Open full patient journey</code>.",
            "Use <code>Next</code> and <code>Previous</code> in the bottom toolbar. The middle dropdown jumps to a chosen step. The step number and title change together.",
            "Open <code>Reports</code>, <code>Appointments</code>, <code>History</code> or another patient page to inspect the <strong>same step</strong>. Switching pages does not reset your position.",
            "Select <code>How to use</code> for short instructions. <code>Exit review</code> returns to the current live patient page.",
          ],
          notes: [{ text: "<strong>Pressed Next, but the home page looks the same?</strong> Some records only change reports, history or details. The toolbar tells you when this page has no visible change. Check the step number, then open the relevant patient page." }],
          details: [
            { title: "Why are there many steps here, but only two pages elsewhere?", body: "<p>The <strong>full journey (Step)</strong> rebuilds each stage from approved records. It is not a claim that every stage was actually published at the time.</p><p>The <strong>published page archive (Page)</strong> contains only saved pages that staff actually published, so it may be shorter. Open it through <code>How to use</code> → <code>View published page archive</code>. Select <code>Back to full journey</code> to return.</p><p>Neither review mode calls AI, publishes content or clears records. Use section 1 to generate new updates.</p>" },
          ],
        },
        {
          id: "patient", title: "3. Find information on the patient pages", nav: "Patient pages",
          intro: "These links show the current published information. In journey review, the same pages show the selected step instead.",
          links: [["flu", "Open influenza patient page"], ["diabetes", "Open diabetes patient page"]],
          rows: [
            ["Home", "Start here: the current situation, what to do or who to wait for, and the next arrangement."],
            ["My care", "Current care instructions, medicines and related explanations."],
            ["Appointments", "Time, place, preparation and the valid arrangement after a reschedule or cancellation."],
            ["Reports", "Test results, report status and whether an explanation is recorded."],
            ["History", "The sequence of care records, with details and sources."],
            ["Health profile", "Recorded long-term conditions, current devices and medicine allergies."],
            ["New information", "Newly published information. Select an update to open its related content. The number shows unread items."],
            ["Contact", "Recorded contact details and available callback requests. Requests cannot be submitted in journey review."],
          ],
          notes: [{ text: "Times are shown in Finland's local time. If a source only gives a month or says the time is unconfirmed, the page does not invent a precise time. Callback requests in this demo do not contact a real hospital." }],
        },
        {
          id: "knowledge", title: "4. Add or update knowledge content", nav: "Knowledge library",
          intro: "Manage general health information, care explanations, images and videos. The patient's own treatment plan still comes from their clinical records.",
          links: [["knowledge", "Open knowledge library"]],
          steps: [
            "Search the library and select an article, or choose <code>New article</code>.",
            "In <code>Overview</code>, enter the title, short explanation and audience. In <code>Content & media</code>, use <code>Add content block</code> to add text, images, video, audio or a source link.",
            "In <code>Sources</code>, use <code>Link source</code> to attach an existing source, or <code>Add source</code> to enter a new one.",
            "Select <code>Save draft</code>. Use <code>Preview content</code> to check the layout, including <code>Phone · 390 px</code> for a phone preview.",
            "In <code>Display rules</code>, select the relevant <code>Care step types</code>. Select <code>Preview matching care steps</code> to check where the article would appear. Check the matches again after editing the draft.",
            "Select <code>Publish</code>, then confirm <code>Publish for patients</code>. Only the published version is available to patient pages. Saving a draft or previewing does not replace the published version.",
          ],
          details: [
            { title: "Want patients to open an external educational page?", body: "<p>Choose <code>Add source link</code>, enter a title, and link or add a source with its original URL under <code>Sources</code>. Save the draft, check display rules and matches, then publish. Patients can then open the original page beside a matching care step.</p><p>To add a reference to an article instead, use <code>Link source</code> or <code>Add source</code> in that article's <code>Sources</code> section.</p>" },
            { title: "Need to undo a publication or stop using an article?", body: "<p><code>View publication history</code> shows published versions. <code>Restore and publish</code> publishes an earlier version's content as a new version. <code>Retire current version</code> withdraws the current publication. <code>Discard draft changes</code> removes unpublished edits only. Read the confirmation before proceeding.</p>" },
          ],
        },
        {
          id: "import", title: "5. Try another source record", nav: "Import records",
          intro: "This is optional. Get familiar with the two demo patients first. Use simulated or de-identified material only.",
          steps: [
            "In the clinician workspace, open <code>Step-by-step simulation</code> → <code>Import source records</code>.",
            "For a built-in example, select <code>Example source records</code>, then <code>Use these records</code>. <code>Download original records</code> lets you read the original first.",
            "For your own record, choose a new patient pathway under <code>Add records to</code>. If you have selected a previously imported pathway, you can add to that one instead. You cannot add records to the two fixed demo patients. Upload a .txt / .json file or paste the original text. The limit is 1 MB; PDF is not supported.",
            "If the source has no record date, fill in <code>Record date</code>. Use the date of the note, not a future appointment date. Select <code>Prepare for review</code> (or <code>Prepare record for review</code> when adding), wait for the proposal, then review and publish it.",
          ],
          notes: [{ text: "Importing and AI processing do not guarantee correct content. Check the source. A preview is still a proposal until it is published." }],
        },
        {
          id: "questions", title: "6. If something is unclear", nav: "Common questions",
          questions: [
            ["Why is the patient page unchanged, or still being prepared?", "Check for a pending proposal in the clinician workspace. Only <code>Publish update</code> shares it with the patient; refresh the patient page after publishing. Make sure you opened the same patient. After a reset, having no published pathway yet is expected."],
            ["What if generation fails?", "Keep the page open and follow the prompt to <code>Retry generating this update</code>. If the status is temporarily unavailable, refresh and check the progress first. Do not repeatedly generate or immediately reset. A failed new proposal does not automatically clear published content."],
            ["Why can't I generate the next update?", "Finish the pending proposal first: publish it or select <code>Do not publish</code>. If processing is still running, wait for it to finish."],
            ["Why does journey review have no steps?", "There may be no approved records available yet, or the published page archive may be empty. Try the full journey. If it still has no steps, check the clinician workspace for approved content."],
            ["The page will not open, or asks me to sign in.", "Use the demo account provided by your team. A 401 response means sign-in did not succeed. A 503 usually means the service is starting or temporarily unavailable; wait a minute or two and refresh. Contact the project maintainer if it continues."],
            ["Which mode should I use to show a teammate?", "To demonstrate or check pages, use journey review in section 2. To demonstrate AI processing new records, use step-by-step simulation in section 1. Simulation progress for a patient is shared, so coordinate with teammates before clearing or publishing."],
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
