/* 中英使用说明的唯一内容来源。流程或按钮变化时，两种语言同次更新。 */
(() => {
  "use strict";
  const updated = "2026-12-07";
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
            { title: "旧护理说明的适用时间不清楚？", body: "<p>没有待审核内容时，点 <code>Review instruction context</code> 核对原记录。顶部三个入口可直达背景对照、<code>Learn</code> 页预览和发布决定。需要时展开完整原文；没核查成功的记录会单独列出，保留原内容。</p><p>这不是重新制定治疗。核对后再发布；失败、没有变化或选 <code>Do not publish</code> 都保留原患者页。</p>" },
            { title: "想演示医院系统里的改动？", body: "<p>假设病例数据来自医院系统：医院那边改了记录，这里会跟着更新。患者页至少发布过一次后，用侧栏 <code>Hospital system sends a change</code>。在 <code>Change</code> 选择：<code>Change an appointment time or place</code>（改时间或地点）、<code>Cancel an appointment</code>（取消）、<code>Book a new appointment</code>（新增预约）或 <code>Correct an error in a record</code>（用预先准备好的更正修正记录错误）。按提示填写后点发送按钮，系统会像收到医院推送一样自动开始处理，不用再点生成。</p><p>默认生成待审核提案，核对后点 <code>Publish update</code> 才会改变患者页；勾选 <code>Publish automatically after processing</code> 则处理成功后直接发布，并在发布记录中写明是自动发布。只能改当前仍有效、已发布的预约；有待审核内容时要先发布或拒绝。患者页只把新信息当作当前内容，改期和取消会写明原来的安排已不再有效，更正不再显示原来的错误值；医院原始记录全部保留。</p><p>演示改期（如把医生预约从 9:20 改到 10:00）：先推进到预约已发布的那一步，并在另一台设备或窗口打开患者页。发布后，患者页顶部会弹出一张模拟手机推送的通知卡（“Appointment time changed …”，点开进入这条更新）；首页卡片、Pathway 当前一步和预约详情都显示黄色 <code>Appointment time updated</code> 框，写明新时间、原来的时间和日期是否改变；原来的到达时间等旧安排移到 <code>Clinical Notes</code> 的 <code>Earlier plan details</code>。</p><p>发出医院变化后，原剧本剩下的记录不再发送，避免和新情况矛盾；可以继续发其它医院变化。想重新走完原剧本，点 <code>Reset this case</code>。每次处理都会调用大模型，重置后从头重放会多次调用，演示前请留意额度。</p>" },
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
            "<strong>查看页面。</strong>从 <code>Profile</code> 打开 <code>Test Results</code>（化验报告）或 <code>Upcoming appointments</code>（预约）。点 <code>Home</code> 回首页，仍在同一步。<code>Exit review</code> 返回正式患者页。",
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
          intro: "手机从底部切换 Home、Pathway、Learn、Contact、Profile 五个栏目，电脑的五个入口在顶部。页面右上角的铃铛是 Updates，数字是未读条数。回看时，切换页面会保留当前步骤；回看不包含已读和未读通知，可在 Pathway 查看当步记录。",
          links: [["flu", "打开流感患者页"], ["diabetes", "打开糖尿病患者页"]],
          rows: [
            ["Home", "深蓝卡片就是当前这一步：还没发生的预约显示时间、地点和 <code>View appointment details</code>；都已发生时显示 <code>Current situation</code> 和何时联系医护。改期、取消等变化在卡片里的黄色框说明。下方用 <code>View current pathway</code> 进入 Pathway，用 <code>Read care instructions</code> 进入 Learn。"],
            ["Pathway", "完整就医经历，从早到晚排列；同一天里已发生的在前、计划中的在后。打开页面时自动滚到标着 <code>Current step</code> 的当前这一步，从详情返回时回到原来的位置。记录写明这次就诊过程已结束时，不再标当前一步，时间线末尾显示 <code>This care pathway has ended</code> 卡片，写明何时联系医护，并有 <code>Contact your care team</code> 入口，此时也不显示 <code>Possible next steps</code>。点任意一张卡片进入这一步的独立详情页：先看 <code>Overview</code>，原记录的其余内容和来源在 <code>Clinical Notes</code> 中展开；用 <code>Back to pathway</code> 返回。记录中有相关诊断时，时间线下方的 <code>Possible next steps</code> 列出这类就医的一般后续步骤，仅作一般信息，不是为患者安排的计划。页面底部有 <code>View test reports</code> 和 <code>View appointments</code>；预约详情的 <code>Finding the place</code> 显示地址、文字路线和楼层图（楼层图可点开放大）。"],
            ["Learn", "顶部两张卡：<code>Your care instructions</code> 跳到下方医护给的当前用药和护理说明，<code>About your condition</code> 跳到一般健康知识。"],
            ["Contact", "<code>Messages</code> 列出医护发来的消息，点开阅读，用 <code>Back to Contact</code> 返回。消息正文按医护写的原话逐行显示（<code>The message</code>），不经 AI 改写或摘要；选其它语言时是逐句直接翻译。看不懂可以用下方的助手解释。下面是申请回电和紧急求助电话（116117、112 的按钮可直接拨打）。<code>Your callback requests</code> 列出还在等待处理的回电请求：发送时间、关于哪一项、患者自己写的内容（经助手发送的只显示原话，不显示给医护的芬兰语）；点 <code>Withdraw this request</code> 并确认可撤回，医护端会显示“Withdrawn by the patient”，不再为此回电。已处理的请求收在 <code>Earlier requests</code> 里；已撤回的请求在患者端只保留 24 小时，之后不再显示，医护端仍保留“Withdrawn by the patient”记录。回看时不能提交申请。最上面的 <code>Ask about your care</code> 打开智能助手：推荐问题按这位患者自己的病历生成（如下次预约、检测结果、病历里出现的医学词）。助手只依据患者能看到的已发布病历讲解内容、回答一般健康问题，并在下方列出出处；按病历里的“当前时间”判断哪些安排已过、哪些还没到；能接着上一句理解追问，问题不清楚时会给出几个可能的意思让患者选。回答会用加粗、分点等格式，时间、地点、要带的东西放进醒目的要点卡片。助手默认用界面语言，但每次都跟随患者这条消息的语言回答（例如界面是乌克兰语、用英语提问就用英语回答）。它不诊断、不判断症状、不给用药建议；提到胸痛、呼吸困难等危险信号时固定提示拨打 112／116117。需要医护回答的问题，助手会用患者的语言起草一条消息，患者可以修改，点 <code>Send to my care team</code> 才发出；医护作为一条回电请求收到芬兰语版本，并附患者原话，看不到聊天。发送后患者可展开查看医护收到的芬兰语内容。除了这个页面，还可以就地提问：每个步骤页（检测结果、用药说明、预约等）下方有 <code>Questions about this step?</code> 卡片（检测结果、用药说明、预约各有对应的标题），给出两个针对这一步的问题，点一下直接问；页头的对话气泡按钮 <code>Ask the assistant about this page</code> 随时可用；<code>Explain these words</code> 里每个词下面有 <code>Explain this for my situation</code>。这些入口都会从屏幕底部滑出半屏面板（可点 <code>Full screen</code> 放大），原页面还在后面可以对照，助手先围绕这一步回答，起草给医护的消息也会写明是关于哪一项。面板和这个页面是同一段对话，按话题自动分段：从不同卡片或词点进来、闲置超过 30 分钟、或病历有更新后，都会开始新话题（显示“新话题：……”分隔线），发给助手的只有当前话题；之前的话题收在 <code>Earlier conversation</code> 里，病历更新前的对话会注明“以当前页面为准”。最多保留最近 3 个话题、30 条消息；<code>Clear chat history</code> 可随时清除（已发给医护的请求不受影响）。聊天只保存在当前浏览器标签页，不存到服务器；回答会边生成边显示：先出现“正在查看你的病历”，随后文字逐步出现，下方标“正在和你的病历核对…”；写完核对通过才显示要点卡片和出处，没通过就撤下这段文字，换成“无法可靠回答”并起草给医护的消息。从提问到开始出字通常约 3 到 8 秒（模型服务繁忙时会更久），会调用模型。输入框和推荐问题固定在底部；在“联系”页和助手页不显示页头的问助手按钮，用页面上的大入口即可。"],
            ["Updates（右上角铃铛）", "看新报告、预约变更、护理更新和医护消息。数字是未读条数。点 <code>Mark all as read</code> 后，已读通知仍可在 <code>Read updates</code> 中查看，没有未读时这一组会直接展开；列表只显示每条通知的开头，点通知会进入独立详情页。同一个预约或同一份报告的几次变化合成一条：显示最新的一条，较早的折叠在 <code>N earlier updates about this</code> 里，点开最新一条时整组一起算已读，铃铛数字也按“几件事”计。演示病例的 <code>Shared</code> 时间用病例里的时间，和页头 <code>Updated</code> 一致。报告后来有更正时，点 <code>View current report</code> 查看最新版。"],
            ["Profile", "按团队设计分两组。<code>Health information</code>：<code>Past Care Pathways</code> 打开 Pathway 就诊路径页（项目只有当前这一条路径，含已经走过的步骤，没有更早的独立路径），<code>Upcoming appointments</code> 打开预约页，<code>Test Results</code> 打开化验报告页，<code>Health profile</code> 打开健康档案。这些页面里的详情都会进入独立详情页。<code>Application settings</code>：<code>Language</code> 点开后在行下方展开语言选择，<code>Help &amp; Support</code> 打开 Contact 联系页；<code>Account Settings</code>、<code>Accessibility</code>、<code>Terms &amp; Conditions</code>、<code>Privacy Policy</code>、<code>About</code> 目前只有外观，点开只在行下方显示“此功能在本应用中暂未提供”，不会跳转。Updates 从页面右上角的铃铛进入。<code>Language</code> 可把患者端界面切换为 English、العربية（阿拉伯语，从右往左排版）、Українська、中文或 বাংলা。第一次打开时按手机或浏览器的语言自动选择，不支持的语言用英文；选择记在患者账号上，换一台设备打开也是同一种语言（网址里带 <code>?lang=</code> 时以网址为准，并改存到账号上）。病历内容由英文原文自动翻译，每句都核对过数字、否定和“疑似”等说法，没通过核对的句子保留英文。医护每发布一次更新，系统就在后台把新内容翻译成该患者账号上的语言；译好之后页面才更新并弹出推送，通常晚 10 到 30 秒，一次更新改写整条路径时约 1 分钟，最多等 90 秒，仍未译好就先显示英文、随后补上。英文原文始终同时保留，切换到 English 立即可看。第一次切换到某种语言时，页面顶部会显示“正在准备”的提示，准备好后自动刷新。原始病历、报告、通知详情、院区路线和词语解释也一并翻译；患者需要和标识牌、药盒、电话或其他系统对上的内容保留原样：人名、街道地址、药名、检测代码（如 PCR、COVID-19）、编号、网址、应用名称（如 OmaKanta）和标识上的字母（如 A 入口）；机构和服务名称写成“译名（原名）”，例如“北部健康中心（North Health Centre）”。切换语言后，这些点开才看到的内容还要再过几分钟才全部译好，期间页面会显示“正在翻译本页剩余内容”并自动补上。页面顶部会注明“由英文自动翻译，以英文原文为准”，可点“查看原文”切换。"],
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
          id: "questions", title: "5. 卡住时先看这里", nav: "常见问题",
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
            { title: "Unclear when earlier instructions apply?", body: "<p>With no review waiting, select <code>Review instruction context</code>. The three links at the top go to the context comparison, the <code>Learn</code> page preview and the publication decision. Expand the complete original paragraphs when needed. Unchecked records are listed separately; their existing content is kept.</p><p>This does not create a new treatment plan. Check before publishing; failure, no proposed change, or <code>Do not publish</code> keeps the patient's existing page.</p>" },
            { title: "Want to demonstrate a change made in the hospital system?", body: "<p>The case data is treated as coming from a hospital system: when the hospital changes a record, this pathway follows. After the patient page has been published at least once, use <code>Hospital system sends a change</code> in the sidebar. Under <code>Change</code>, choose <code>Change an appointment time or place</code>, <code>Cancel an appointment</code>, <code>Book a new appointment</code> or <code>Correct an error in a record</code> (a prepared, checked correction). Fill in the fields and select the send button. Processing starts automatically, like a hospital update; you do not need to generate it.</p><p>By default a proposal waits for review, and the patient page changes only after <code>Publish update</code>. If <code>Publish automatically after processing</code> is ticked, a successful update is published straight away and recorded as an automatic publication. Only a current, published appointment can be changed, and any waiting review must be published or rejected first. The patient page treats the new information as current; reschedules and cancellations say the earlier arrangement no longer applies, and corrections do not repeat the wrong value. Every original hospital record is kept.</p><p>To demonstrate a reschedule (for example moving the doctor's appointment from 9:20 to 10:00), first advance to the step where the appointment is published, and keep the patient page open on another device or window. After publication, a notification card that imitates a phone push appears at the top of the patient page (“Appointment time changed …”; select it to open the update). The Home card, the current Pathway step and the appointment details all show a yellow <code>Appointment time updated</code> box with the new time, the previous time and whether the date changed; the earlier arrival time and other old arrangements move to <code>Earlier plan details</code> under <code>Clinical Notes</code>.</p><p>After a hospital change, the remaining story records are no longer sent, so they cannot contradict the new situation. You can still send further hospital changes. To replay the original story, select <code>Reset this case</code>. Each update calls the AI model, and replaying from the start calls it many times, so keep an eye on the model budget before a demo.</p>" },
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
            "<strong>Browse the pages.</strong> Use <code>Profile</code> to open <code>Test Results</code> or <code>Upcoming appointments</code>. Select <code>Home</code> to return to the home page at the same step. <code>Exit review</code> returns to the live patient page.",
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
          intro: "Switch between the five sections Home, Pathway, Learn, Contact and Profile at the bottom on a phone or at the top on a computer. The bell at the top right is Updates; its number shows unread updates. In journey review, switching pages keeps you on the same step. To see what was recorded at that step, open Pathway. The Updates inbox is only available in the live patient view.",
          links: [["flu", "Open influenza patient page"], ["diabetes", "Open diabetes patient page"]],
          rows: [
            ["Home", "The dark blue card is your current step: an appointment that has not happened yet shows its time, place and <code>View appointment details</code>; when everything has happened it shows <code>Current situation</code> and when to contact your care team. A yellow box in the card explains changes such as a new time or a cancellation. Below it, <code>View current pathway</code> opens Pathway and <code>Read care instructions</code> opens Learn."],
            ["Pathway", "Your complete care journey, from earliest to latest; on the same day, steps that have happened come before planned ones. The page opens scrolled to the card marked <code>Current step</code>, and returning from a detail page keeps your place. When the record says the care episode is complete, no step is marked current; a <code>This care pathway has ended</code> card at the end says when to contact the care team and links to <code>Contact your care team</code>, and <code>Possible next steps</code> is not shown. Select any card to open that step on its own page: read the <code>Overview</code> first; the rest of the record and its sources are under <code>Clinical Notes</code>. Use <code>Back to pathway</code> to return. When a related diagnosis is recorded, <code>Possible next steps</code> below the timeline lists the usual later steps for this kind of care; it is general information, not a plan made for the patient. <code>View test reports</code> and <code>View appointments</code> are at the bottom of the page; in appointment details, <code>Finding the place</code> shows the address, written directions and a floor plan you can enlarge."],
            ["Learn", "Two cards at the top: <code>Your care instructions</code> jumps to the current medicines and care instructions from your care team below, and <code>About your condition</code> jumps to general health information."],
            ["Contact", "<code>Messages</code> lists messages from your care team; select one to read it and use <code>Back to Contact</code> to return. The message text is shown line by line exactly as the care team wrote it (<code>The message</code>), with no AI rewriting or summary; in other languages it is a direct sentence-by-sentence translation. The assistant below can explain anything unclear. Below are callback requests and urgent help numbers (the 116117 and 112 buttons can be dialled directly). <code>Your callback requests</code> lists requests still waiting for the care team: when each was sent, what it is about and what the patient wrote (for messages sent through the assistant, only the patient's own words, not the Finnish text for the care team). <code>Withdraw this request</code>, after confirmation, withdraws it; the care team then sees “Withdrawn by the patient” and does not call back about it. Handled requests are folded under <code>Earlier requests</code>; withdrawn requests stay visible to the patient for 24 hours and then disappear from the patient page, while the care team keeps the “Withdrawn by the patient” record. Requests are disabled in journey review. <code>Ask about your care</code> at the top opens the assistant. Its suggested questions come from this patient's own record (for example the next appointment, a test result or a medical word in the record). It explains only the published record the patient can see and answers general health questions, listing the steps it used; it judges what is past or still to come from the record's current time, understands follow-up questions, and when a question is unclear it offers a few likely meanings to choose from. Answers use bold text and lists, and times, places and things to bring appear in a highlighted key-facts card. The assistant starts in the interface language but always replies in the language of the patient's latest message (for example, with a Ukrainian interface an English question gets an English answer). It does not diagnose, assess symptoms or advise on medicines, and danger signs such as chest pain or breathing difficulty always get a fixed message to call 112 or 116117. When a question needs the care team, the assistant drafts a message in the patient's language; the patient can edit it and nothing is sent until they select <code>Send to my care team</code>. The care team receives it as a callback request in Finnish, together with the patient's own words, and does not see the chat; after sending, the patient can open the Finnish text that was sent. Questions can also be asked in place: every step page (a test result, medicine instructions, an appointment and so on) has a “Questions about this step?” card with two questions about that step that are asked with one tap; the speech-bubble button in the page header (“Ask the assistant about this page”) is always available; and each word under “Explain these words” has “Explain this for my situation”. All of these open a half-screen panel from the bottom (<code>Full screen</code> enlarges it) while the page stays behind it for comparison; the assistant answers about that step first, and a drafted care-team message names the item it is about. The panel and this page share one conversation, split into topics automatically: coming from a different card or word, 30 minutes without activity, or a care record update starts a new topic (shown with a “New topic: …” divider), and only the current topic is sent to the assistant. Earlier topics are folded under <code>Earlier conversation</code>, and conversations from before a record update are marked to check the current page. At most the last 3 topics and 30 messages are kept; <code>Clear chat history</code> deletes them at any time (requests already sent to the care team are not affected). The chat stays in the current browser tab and is not stored on the server; answers appear as they are written: first “Looking at your care record…”, then the text grows with “Checking against your record…” below it; the key-facts card and sources appear only after the finished answer passes the checks, and if it does not, the text is withdrawn and replaced with “could not answer reliably” plus a draft message to the care team. The first words usually appear about 3–8 seconds after asking (longer when the model service is busy), and each answer calls the model. The input box and suggested questions stay at the bottom; the header assistant button is not shown on the Contact and assistant pages, which have their own large entry."],
            ["Updates (bell, top right)", "See new reports, appointment changes, care updates and messages. The number shows unread updates. After selecting <code>Mark all as read</code>, you can still open them under <code>Read updates</code>, which opens automatically when nothing is unread. The list shows the start of each update; select one to read it in full on its own detail page. Several changes to the same appointment or the same report appear as one update: the latest is shown and the earlier ones are folded under <code>N earlier updates about this</code>. Opening the latest marks the whole group as read, and the bell counts each such group once. In demo cases the <code>Shared</code> time uses the case clock, matching <code>Updated</code> at the top of the page. If a report was corrected, select <code>View current report</code> for the latest version."],
            ["Profile", "Two groups, following the team design. <code>Health information</code>: <code>Past Care Pathways</code> opens the Pathway page (the project has only the current pathway, including steps already completed, with no separate earlier pathways), <code>Upcoming appointments</code> opens Appointments, <code>Test Results</code> opens Test reports and <code>Health profile</code> opens the health profile. Their details open as their own pages. <code>Application settings</code>: <code>Language</code> expands the language choice below the row, and <code>Help &amp; Support</code> opens Contact. <code>Account Settings</code>, <code>Accessibility</code>, <code>Terms &amp; Conditions</code>, <code>Privacy Policy</code> and <code>About</code> are layout only for now: selecting one shows “This is not available in this app yet.” below the row and opens nothing. Updates is the bell at the top right. <code>Language</code> switches the patient interface to English, العربية (Arabic, right-to-left), Українська, 中文 or বাংলা. On first opening, the language follows the phone or browser language, falling back to English. The choice is saved on the patient account, so another device opens in the same language (a <code>?lang=</code> in the address wins and is saved to the account). Care record content is translated automatically from the English original; each sentence is checked for numbers, negations and words such as “suspected”, and any sentence that fails stays in English. Each time the care team publishes an update, the new content is translated in the background into the language saved on the patient account; the page updates and shows the push notification only once that is ready, usually 10–30 seconds later, about a minute when an update rewrites the whole pathway, and at most 90 seconds, after which English is shown first and the translation follows. The English original is always kept, so switching to English is immediate. The first time a language is chosen, a “preparing” note appears at the top and the page refreshes by itself when ready. Original records, reports, update details, site directions and word explanations are translated too; anything the patient must match with signs, packages, phone calls or other systems stays as written: people's names, street addresses, medicine names, test codes (such as PCR and COVID-19), reference numbers, web addresses, app names (such as OmaKanta) and letters on signs (such as Entrance A). Organisation and service names show the translation followed by the original, for example “北部健康中心（North Health Centre）”. After a language switch, this tap-to-open content takes a few more minutes to be fully translated; meanwhile the page shows “Translating the rest of this page…” and fills it in by itself. The page notes that the content was translated automatically and that the English original is the official record; <code>Show original</code> switches back."],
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
          id: "questions", title: "5. If something is unclear", nav: "Common questions",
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
