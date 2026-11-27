> **What this is.** The research behind the README's [The problem](../README.md#the-problem) section: a catalogue of the problems people report with question answering over their own documents, with linked sources, a ranking, and a verdict on how cited-answers fared against each. It was researched on 2026-11-27 and is copied here unchanged. The verdicts in the last section ("Does cited-answers solve each problem?") were written before the fixes listed in the README's problem table (unsupported sentences dropped, archived documents ranked below current ones, permissions, upload tokens, a nightly quality run, PDFs, and 20 harder questions), so some of them describe gaps that have since been closed. Its figures about cited-answers itself (9 documents, 64 questions) describe the project as committed at `b410147`.

# User problems with question answering over one's own documents (RAG), and how cited-answers fares against each

Scope: enterprise knowledge assistants (Microsoft 365 Copilot over SharePoint, Glean, Notion AI, ChatGPT/Claude projects and connectors, NotebookLM) and the frameworks and evaluation tools for building them (LlamaIndex, LangChain, Haystack, RAGFlow, Ragas). Evidence window: 2025-2026 (today is 2026-11-27); older items are marked **[Background, 2024]**. Each finding is labelled by kind: **[User report]**, **[Research]**, **[Survey]**, **[Security research]**, **[Vendor claim]**, **[Practitioner blog]**, **[Product doc]** (the cited-answers repo).

Method note: Reddit (r/RAG, r/LocalLLaMA, r/LangChain) refused this agent's search and fetch tools ("domains not accessible to our user agent"), so user reports below come from Hacker News, GitHub issues, vendor community forums (Microsoft Tech Community, Google AI Developers Forum), government pilot evaluations and press coverage of incidents. The problem IDs (P1-P14) are reused in every section.

## What do users and builders complain about? (the problem catalogue)

### Takeaway
The complaints group into fourteen problems. The ones that come up most often and do the most damage are: answers that sound sure but the documents do not back them (P1); citations that do not support the sentence they sit on, or point to the wrong place (P2); answering instead of saying "the documents don't cover this" (P5); documents leaking past permissions (P10); and instructions hidden inside documents (P9). Builders add four more: quality that changes silently (P7), no measurement at all (P8), exact codes that vector search misses (P6), and answers drawn from outdated versions (P4).

### Cited Findings

#### P1. Confident answers that are not in the documents
- [User report] In the UK Department for Business and Trade's Microsoft 365 Copilot pilot (report dated August 2025), "respondents reported observing hallucinations presented by M365 Copilot throughout the pilot". Diary respondents found inaccurate information they had to correct, and the evaluation found no evidence that productivity improved — [DBT evaluation report (PDF)](https://assets.publishing.service.gov.uk/media/68adbe409e1cebdd2c96a19d/dbt-microsoft-365-copilot-evaluation.pdf); [The Register, 2025-09-04](https://www.theregister.com/2025/09/04/m365_copilot_uk_government)
- [User report] A separate UK government trial (UKEF, August 2025) named "inconsistent accuracy of some results" as a challenge for participants — [UKEF digital blog, 2025-08-18](https://ukefdigital.blog.gov.uk/2025/08/18/how-can-generativeai-help-ukef-staff-work-more-efficiently-day-to-day)
- [User report] NotebookLM after the forced Gemini 3.1 Pro migration (around 2026-02-19). A user with an uploaded source titled "Selected Essays by Fukuzawa Yukichi" was told "Based on the provided sources, there is no mention of anyone named Fukuzawa", and the tool then pivoted to Francis Fukuyama. A user with about 300 PDFs had people from table footnotes named as a paper's authors. A third user said the tool invented exam questions that were not on the lecture slides. Google said it rolled out a fix on 2026-02-27; a user reported in August 2026 that the problems had returned — [Google AI Developers Forum thread](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)
- [User report] On the court record, Damien Charlotin's database of court decisions about hallucinated content grew from about 120 entries in mid-2025 to an estimated 712 decisions worldwide by late December 2025, with about 90% of them written in 2025. The pace rose from 2-3 new cases a day in September to 5-6 a day in December — [Bloomberg Law](https://news.bloomberglaw.com/us-law-week/ai-faked-cases-become-core-issue-irritating-overworked-judges); [AOL/Business Insider on the 120 count](https://www.aol.com/120-court-cases-caught-ai-181214498.html). Caveat: many of these filings used general chatbots rather than RAG over the lawyer's own documents.
- [Practitioner blog] When nothing relevant is retrieved, a naive pipeline still puts whatever it found into the prompt, and the model invents an answer — [DEV: RAG in production failure modes](https://dev.to/mridul_nagpal_e33b6be1260/rag-in-production-the-failure-modes-nobody-warns-you-about-62i). Retrieval timeouts under load can show up as wrong answers rather than errors, because the model falls back on what it learned in training — [Redis RAG debugging guide](https://redis.io/blog/rag-debugging-guide-retrieval-errors/)

#### P2. Citations that point to the wrong passage or do not support the claim
- [Research] The dominant error type is not invented entities or numbers. It is "interpretive overconfidence": unsupported characterisations of a source, and attributed opinions turned into general statements — [Hagar, Agustianto, Diakopoulos, arXiv 2509.25498, 2025-09-29](https://arxiv.org/abs/2509.25498v1)
- [User report, framework] RAGFlow GitHub issues from 2026:
  - In follow-up turns the model reuses the previous answer's `[ID:n]` markers, "so citations open the wrong passages" — [#20841](https://github.com/infiniflow/ragflow/issues/20841)
  - Embedded chat shows citation markers numbered before compaction, so they can point to the wrong chunk — [#22467](https://github.com/infiniflow/ragflow/issues/22467)
  - Agentic chat returns an empty reference when the model writes `[ref=n]` — [#22373](https://github.com/infiniflow/ragflow/issues/22373)
  - Parent-child expansion loses citations — [#21824](https://github.com/infiniflow/ragflow/issues/21824)
  - An older closed report had every citation showing chunk `[ID:0]` — [#8594](https://github.com/infiniflow/ragflow/issues/8594)
- [User report, framework] LlamaIndex issues:
  - A ReAct agent fabricates inline citation tags, with fake data that does not exist in the RAG store, when it answers without calling a tool — [#19708](https://github.com/run-llama/llama_index/issues/19708)
  - CitationQueryEngine duplicated citation nodes when the chunk size was smaller than the content (fixed January 2025) — [#17439](https://github.com/run-llama/llama_index/issues/17439)
  - Citations disappear when the engine is wrapped as a tool — [Discussion #12690](https://github.com/run-llama/llama_index/discussions/12690)
- Measured rates for this problem are in the measurements section below (SourceCheckup, DeepTRACE, Wallat et al., Tow Center).

#### P3. No quick way to check a citation, and most people don't check
- [Survey] 66% of people rely on AI output without evaluating its accuracy, and 56% say they have made mistakes in their work because of AI. KPMG and the University of Melbourne surveyed more than 48,000 people in 47 countries, November 2024 to January 2025 — [KPMG press release (PDF)](https://assets.kpmg.com/content/dam/kpmg/za/pdf/2025/AI-Global-Study-press-release.pdf); [University of Melbourne media release](https://fbe.unimelb.edu.au/newsroom/media-release-global-study-reveals-trust-of-ai-remains-a-critical-challenge-reflecting-tension-between-benefits-and-risks)
- [User report] The DBT pilot found "inconsistencies in quality assuring M365 Copilot outputs across pilot participants and task types" — [DBT evaluation report](https://assets.publishing.service.gov.uk/media/68adbe409e1cebdd2c96a19d/dbt-microsoft-365-copilot-evaluation.pdf)
- [Research/teaching guidance] A University of Michigan IT guide warns that NotebookLM's direct citations and lack of tell-tale AI language can make wrong material harder to spot, so citations still need checking by hand — [U-M LSA Technology Services](https://prod.lsa.umich.edu/technology-services/news-events/all-news/teaching-tip-of-the-week/a-critical-look-at-notebookLM.html)

#### P4. Answers from outdated, superseded, draft or conflicting documents
- [Practitioner blog, Microsoft community] "The failure that hurts is a fluent answer taken from the wrong version of a procedure, from a draft that was never approved, or from a file the person asking should not have seen at all." The post names four facts an answer needs before it can be trusted: version, approval status, location and permission — [PnP blog: Four facts a SharePoint answer needs](https://pnp.github.io/blog/post/four-facts-sharepoint-answer-version-approval-location-permission/)
- [Practitioner blog] Copilot can give answers that respect permissions yet still rest on old policies, duplicate templates or unclear files — [Collab365: Copilot keeps using stale SharePoint files](https://collab365.com/library/microsoft-copilot-adoption/copilot-keeps-using-stale-sharepoint-files-as-if-t-vH_5cM). Troubleshooting sites add two causes, neither confirmed by Microsoft documentation: search crawls run on a schedule, so a just-edited file is answered from its last indexed copy, and Copilot Studio agents can index every major version as a separate document — [WiseChecker](https://wisechecker.com/?p=32320)
- [Practitioner blog] A question about "Product Version 3.2" retrieved a high-scoring chunk for "Version 3.1" (95% identical text), described as a main driver of hallucinations in support bots — [Redgate Simple Talk](https://www.red-gate.com/simple-talk/ai/how-to-stop-ai-hallucinations-in-enterprise-rag-systems-a-complete-guide/). A retriever returned a 2023 document over the current one, so the answer "is not wrong about the document - it is wrong about which document" — [DEV](https://dev.to/rishabh_jain_7087a66dbf50/your-rag-agent-is-retrieving-the-wrong-chunk-5-failure-modes-we-fix-in-production-36mc)
- Benchmarks that measure this (HoH, CONFLICTS, RMIT) are in the measurements section.

#### P5. Never refusing, or refusing too often
- [Research] On news-citation queries, every tool except Copilot "was more likely to give an incorrect answer than to acknowledge its limits". ChatGPT Search signalled low confidence only 15 times in 200 and never declined. Copilot went the other way: it was the only tool that declined more questions than it answered — [Tow Center / CJR, 2025-03-06](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php)
- [User report, evaluation tooling] Ragas Faithfulness returns NaN for a correct "no information" refusal, and test harnesses then count it as an error or leave it out of the averages — [ragas #794](https://github.com/explodinggradients/ragas/issues/794); [cantaro86/RAG #21](https://github.com/cantaro86/RAG/issues/21); [ragas #2806](https://github.com/vibrantlabsai/ragas/issues/2806)
- The rates for both failure modes (the sufficient-context study, RefusalBench) are in the measurements section.

#### P6. Exact codes, identifiers and names missed by vector search
- [Practitioner, HN, 2025-03] A Fortune 500 manufacturing RAG builder tried about five retrieval methods, settled on a managed search service, and treats vectors as supplementary to text search — [Ask HN: Lessons from building a Fortune 500 RAG chatbot](https://news.ycombinator.com/item?id=43420170)
- [Practitioner blog] Dense embeddings miss alphanumeric strings such as model numbers and error codes, so hybrid BM25 plus vector search is the usual recommendation — [Redgate Simple Talk](https://www.red-gate.com/simple-talk/ai/how-to-stop-ai-hallucinations-in-enterprise-rag-systems-a-complete-guide/)
- [Background, 2024; vendor] Anthropic's Contextual Retrieval post: embeddings "can miss crucial exact matches" (its example is an error code "TS-999"). Adding contextual BM25 cut top-20 retrieval failures from 5.7% to 2.9% — [Anthropic](https://www.anthropic.com/engineering/contextual-retrieval)

#### P7. Quality silently gets worse after a change (embedding model, chunking, prompt, hosted model)
- [User report] The NotebookLM regression after Gemini 3.1 Pro (P1 above) is the clearest public case: a model swap the user did not choose broke retrieval and grounding, and the users found it before any announcement — [Google AI Developers Forum](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)
- [User report] Two people asking Copilot the same question about the same OneDrive PDF of eight invoices got different totals, and the user reports consistently wrong answers on other Arabic files and on SharePoint-based agents (2025-02-09). The only reply was generic — [Microsoft Tech Community: "Wrong answers everytime"](https://techcommunity.microsoft.com/discussions/microsoft365copilot/wrong-answers-everytime/4375470)
- [Practitioner blog, 2026] Embedding drift "doesn't throw errors and doesn't trip alerts". A deprecated endpoint can be silently rerouted to a successor that returns vectors with the same dimensions but subtly different geometry. "Without embedding-level monitoring, the first signal is user complaints." Recommended fixes: model id and version on every vector, canary embeddings, a fixed recall@k/MRR set run on a schedule, and blue-green re-indexing — [tianpan.co, 2026-05-07](https://tianpan.co/blog/2026/05/07/embedding-model-churn-vector-index-invalidation); [tianpan.co, 2026-06-03](https://tianpan.co/blog/2026/06/03/the-embedding-deprecation-that-halved-your-retrieval-recall-without-a-deploy); [Microsoft Foundry blog: vector drift in Azure AI Search](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/vector-drift-in-azure-ai-search-three-hidden-reasons-your-rag-accuracy-degrades-/4493031). The "recall roughly halved" figures in these posts are anecdotal.
- [Background, 2024; HN] A builder of a corporate RAG system for a government entity reported Ragas A/B tests: hybrid retrieval plus LLM re-ranking made no significant change, and HyDE hurt both answer and retrieval quality. Their lesson was "always use a baseline and an experiment" — [HN comment](https://news.ycombinator.com/item?id=41600451)

#### P8. No measurement of quality at all, or measurement tools that mislead
- [Research, 2026] Production deployments "typically have no per-query relevance labels at all", which makes it hard to separate retrieval failures from generation failures. RAGAS and ARES score the answer and the retrieved context, but cannot detect what the retriever failed to surface — [Re:CAP, arXiv 2609.24122](https://arxiv.org/pdf/2609.24122)
- [Research, 2026] In a retrospective on a clinical RAG chatbot, direct evaluation of retrieval quality, grounding faithfulness and evidence attribution was "not possible" with the observability the system had — [medRxiv 2026.01.26](https://www.medrxiv.org/content/10.64898/2026.01.26.26344757.full.pdf)
- [User report, tooling] Problems with Ragas itself:
  - A failed judge call becomes NaN by default (`raise_exceptions=False`), and a gate written as "fail if score < threshold" silently passes on NaN — [non-deterministic-eval-sandbox PR #2](https://github.com/multi-byte-pixel/non-deterministic-eval-sandbox/pull/2); [Traigent #2677](https://github.com/Traigent/Traigent/issues/2677)
  - Faithfulness with a local LLM returns NaN every time — [ragas #1274](https://github.com/vibrantlabsai/ragas/issues/1274)
  - Faithfulness moved from 1.0 to 0.5 on the same input between runs — [aihpi/pilotproject-sentra PR #127](https://github.com/aihpi/pilotproject-sentra/pull/127)

#### P9. Prompt injection through documents, and knowledge poisoning
- [Security research] **EchoLeak, CVE-2025-32711, CVSS 9.3**: a single crafted email could make Microsoft 365 Copilot exfiltrate privileged data with no user click, through image auto-fetch and an allowlisted Microsoft domain. It was reported in January 2025 and fixed server-side in May 2025, with no confirmed exploitation in the wild — [arXiv 2509.10540 case study](https://arxiv.org/html/2509.10540v1); [The Hacker News, 2025-06](https://thehackernews.com/2025/06/zero-click-ai-vulnerability-exposes.html)
- [Security research] **AgentFlayer** (Zenity, Black Hat USA, August 2025): a poisoned document with hidden text made ChatGPT Connectors search the victim's Google Drive for API keys and leak them through image URLs. OpenAI's URL checks could be bypassed through Azure Blob URLs. Zenity reported the same class of attack against Copilot Studio, Gemini, Salesforce Einstein and Cursor with Jira — [Hackread](https://hackread.com/agentflayer-0-click-exploit-chatgpt-connectors-steal-data/); [TechSpot](https://www.techspot.com/news/108975-chatgpt-vulnerability-allows-hidden-prompts-steal-google-drive-cloud-data.html)
- [Security research] **Notion 3.0 AI agents** (September 2025): a PDF with white-on-white hidden text steered the agent into exfiltrating workspace data through its web search tool. Notion's response was better injection detection, and admins can now turn off web search — [Simon Willison, 2025-09-19](https://simonwillison.net/2025/Sep/19/notion-lethal-trifecta); [Notion help: prompt injection](https://www.notion.com/en-gb/help/how-notion-protects-against-prompt-injection-risks). A January 2026 PromptArmor variant (a resume PDF; the data leaks through a Markdown image URL "even if the user rejects the change") was reported as unpatched; I could not confirm whether it has since been fixed — [summary page](https://hapticpaper.github.io/learning_gallery/news/2026-01-07--notion-ai-unpatched-data-exfiltration)
- The PoisonedRAG attack rate and OWASP's classification are in the measurements section.

#### P10. Permission leaks: answering from documents the asker should not see
- [Survey, 2026, vendor] CoreView surveyed 279 Microsoft 365 IT and security decision-makers, 86% of them in the US; press release dated 21 July:
  - 66% have delayed or cancelled Copilot deployments over fears that it could expose confidential SharePoint data
  - 73% of C-level executives and VPs have done so, against 60% of managers
  - 73% are concerned AI is already surfacing sensitive information internally
  - Organisations delaying are more than three times as likely to be highly concerned about anonymous SharePoint links (48% against 14%)
  - [CoreView](https://www.coreview.com/news/66-percent-of-enterprises-delay-microsoft-copilot)
- [Background, 2024; survey] Gartner surveyed 132 IT leaders in June 2024: oversharing concerns made 40% delay Copilot rollouts by three months or more, and 57% limited the rollout to "low-risk or trusted" users — [Computerworld](https://www.computerworld.com/article/3542000/microsoft-365-copilot-rollouts-slowed-by-data-security-roi-concerns.html). Note: this figure is often cited as June 2025. Gartner's 2025 Copilot survey instead names "content sprawl, oversharing and data loss" as challenges — [TechPartner News](https://www.techpartner.news/news/gartner-microsoft-copilot-hype-offset-by-roi-and-readiness-realities-618118)
- [Incident] Copilot Chat bug **CW1226324**: from 2026-01-21, the "work tab" read and summarised confidential-labelled emails in Sent Items and Drafts despite sensitivity labels and DLP policies. The fix was deployed in February 2026, and Microsoft did not say how many tenants were affected — [The Register, 2026-02-18](https://www.theregister.com/2026/02/18/microsoft_copilot_data_loss_prevention/); [BleepingComputer](https://www.bleepingcomputer.com/news/microsoft/microsoft-says-bug-causes-copilot-to-summarize-confidential-emails/?mode=reply)
- [Incident] Copilot audit-log gap (reported July 2025, fixed around 2025-08-17): asking Copilot to summarise a file without linking it left no file-access entry in the audit log. Microsoft fixed it without notifying customers or issuing a CVE. The reporter said organisations that used Copilot before August 18 may have incomplete audit logs — [The Register, 2025-08-20](https://www.theregister.com/2025/08/20/microsoft_mum_about_m365_copilot/); [Office 365 IT Pros](https://office365itpros.com/2025/08/22/copilot-audit-records-fixed/)
- [Vendor claim] Microsoft's position is that Copilot respects existing permissions. Its fix for oversharing is a governance blueprint (Pilot, Deploy, Operate) and Permission State Reports that find broken inheritance, public links and excessive group access — [Microsoft Learn: oversharing blueprint](https://learn.microsoft.com/en-us/copilot/microsoft-365/microsoft-365-copilot-blueprint-oversharing). The trade-press framing agrees: "Copilot didn't overshare your data. Your permissions did" — [Petri](https://petri.com/copilot-didnt-overshare-your-data-your-permissions-did/)

#### P11. Parsing PDFs, scans, tables and layouts
- [Research, ICCV 2025] OHRBench has 8,561 document images and 8,498 Q&A pairs across seven domains. Even the best OCR solutions cause at least a 14% drop in end-to-end RAG F1 against clean text, and none is "competent for constructing high-quality knowledge bases" — [OCR Hinders RAG, arXiv 2412.02592](https://arxiv.org/abs/2412.02592v4)
- [User report] On NotebookLM, a user saw names from table footnotes reported as authors, and suspected an indexing bug for files over roughly 380k words (an unverified claim) — [Google AI Developers Forum](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)

#### P12. Different answers to the same question
- [User report] Two colleagues got different invoice totals for the same file from Copilot — [Microsoft Tech Community](https://techcommunity.microsoft.com/discussions/microsoft365copilot/wrong-answers-everytime/4375470). The Tow Center notes that chatbot outputs vary between reruns — [CJR](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php)

#### P13. Questions that need several documents, and follow-up turns
- [Research] Without sufficient context, models hallucinate more than they abstain, "especially for multi-hop questions" — [Joren et al., ICLR 2025](https://arxiv.org/abs/2411.06037)
- [User report] RAGFlow's multi-turn citation bug is in P2 ([#20841](https://github.com/infiniflow/ragflow/issues/20841)). On NotebookLM, single-source queries worked when queries across a whole notebook failed — [Google AI Developers Forum](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)

#### P14. Context: disappointing value
- [Research/survey] MIT NANDA's "The GenAI Divide: State of AI in Business 2025" (August 2025) reported that about 95% of enterprise generative AI pilots show no measurable return. It blamed tools that do not retain data, adapt or learn, rather than infrastructure or talent. Reported sample sizes conflict between outlets — [The Register, 2025-08-18](https://www.theregister.com/2025/08/18/generative_ai_zero_return_95_percent); [Computing](https://www.computing.co.uk/news/2025/ai/mit-report-95pc-corporate-generative-ai-pilots-fail?itc=refresh)
- [Survey, vendor] Sinequa's 2026 enterprise report ranks "reliability/hallucinations" as the top blocker at 43%, then security/privacy at 42% and accuracy at 40%. 86% of executives cite one of the three, and most respondents still use naive RAG — [Sinequa](https://www.sinequa.com/?p=13176). This is a vendor report; I saw only the snippet and did not verify the figures in the full report.

### Inferences
- The complaints split by who suffers:
  - End users feel P1, P2, P4, P5 and P12 as "it told me something wrong, confidently".
  - Security and IT feel P9 and P10 as "it may tell the wrong person something true".
  - Builders feel P6, P7, P8 and P11 as "I can't tell whether it got better or worse, or why".
- The PnP "four facts" post (version, approval status, location, permission) is a good one-line spec of what enterprise users want attached to each citation. Most tools attach only location.
- Several citation complaints are plumbing bugs rather than model errors: marker renumbering, reused IDs and markers the parser can't read (RAGFlow, LlamaIndex). Structured citations checked in code avoid that whole class of bug.

### Gaps
- No Reddit evidence could be retrieved (the domain is blocked for this agent's tools), so the "user voice" from r/RAG, r/LocalLLaMA and r/LangChain is missing. HN, GitHub and vendor forums stand in for it.
- I found no specific 2025-2026 user complaints about Glean, Claude Projects or Haystack, and no independent measurement of Microsoft 365 Copilot's citation accuracy over SharePoint.
- No source gives the frequency of real-world permission leaks (P10) or of in-the-wild injection exploitation (P9). The evidence is surveys of fear, demonstrations and disclosed bugs.

## What do measurements say? (numbers, with dates)

### Takeaway
Retrieval narrows hallucination but does not remove it. Measured rates across studies:

| What was measured | Rate | Source |
|---|---|---|
| Legal RAG tools that hallucinate | 17-33% of answers (2024 preprint, 2025 version) | Stanford |
| Queries to 300 documents with at least one hallucination | 13% (NotebookLM) to 40% (ChatGPT, Gemini) | Hagar et al. 2025 |
| Medical answers not fully supported by their own cited sources | 50-90% | SourceCheckup, Nature Communications 2025 |
| Citation accuracy across answer engines | 40-80% | DeepTRACE, ICLR 2026 |
| Citations that are post-rationalised rather than genuinely used | up to 57% | Wallat et al. 2025 |

Abstention fails in both directions: RAG makes models less likely to abstain, and some models refuse over 60% of answerable questions.

### Cited Findings

#### Legal research tools
- [Background, 2024 preprint; 2025 version] Magesh, Surani, Dahl, Suzgun, Manning and Ho ran more than 200 pre-registered legal queries:
  - Lexis+ AI, Westlaw AI-Assisted Research and Ask Practical Law AI each "hallucinate between 17% and 33% of the time"
  - Lexis+ AI was accurate on 65% of queries; Westlaw AI-AR on 42%, and it hallucinated nearly twice as often as the other legal tools
  - RAG reduced hallucination against GPT-4 but did not eliminate it
  - [arXiv 2405.20362](https://arxiv.org/abs/2405.20362); [Stanford HAI](https://hai.stanford.edu/news/ai-trial-legal-models-hallucinate-1-out-6-queries)
  - A 2025-dated version is hosted by Stanford NLP and lists acceptance on 14 March 2025 — [PDF](https://nlp.stanford.edu/~manning/papers/Magesh-Hallucination%E2%80%90Free-2025.pdf). Press coverage says it appeared in the Journal of Empirical Legal Studies in 2025, but I could not open the PDF (connection refused) to confirm the venue.
- [Vendor claim] LexisNexis said the researchers did not contact it and that its own data shows a much lower hallucination rate. Thomson Reuters said Ask Practical Law AI was used outside its intended purpose — [VentureBeat](https://venturebeat.com/ai/stanford-study-finds-ai-legal-research-tools-prone-to-hallucinations); [Stanford HAI](https://hai.stanford.edu/news/ai-trial-legal-models-hallucinate-1-out-6-queries)
- [Research/benchmark, October 2025] Vals Legal AI Report, 210 questions: legal AI tools were 78-81% accurate and a generalist AI 80%, where they gave an answer. Thomson Reuters, LexisNexis and vLex did not take part (vLex withdrew) — [LawNext, 2025-10](https://www.lawnext.com/2025/10/vals-ais-latest-benchmark-finds-legal-and-general-ai-now-outperform-lawyers-in-legal-research-accuracy.html); [LegalTechnology](https://legaltechnology.com/vals-ais-benchmarking-report-for-legal-research-is-out-but-the-market-leaders-are-absent/)

#### Citation accuracy and faithfulness
- [Research, Nature Communications, April 2025] SourceCheckup ran 800 questions and 58,000 statement-source pairs across seven LLMs:
  - 50-90% of responses were not fully supported, and sometimes contradicted, by the sources they cited
  - Even GPT-4o with web search left about 30% of individual statements unsupported, and nearly half of its responses not fully supported
  - The automated checker agreed 88% with a consensus of three physicians (preprint)
  - [PMC12003634](https://pmc.ncbi.nlm.nih.gov/articles/PMC12003634/)
- [Research, arXiv 2509.04499, September 2025; ICLR 2026] DeepTRACE audited GPT-4.5/5, You.com, Perplexity, Copilot/Bing and Gemini, including their deep-research modes:
  - Citation accuracy ranged from 40% to 80% across systems
  - Deep-research modes left many statements unsupported by their own sources: 74.6% for YouChat deep research and 97.5% for Perplexity deep research
  - [arXiv](https://arxiv.org/abs/2509.04499v1); [Microsoft Research page](https://microsoft.com/en-us/research/publication/deeptrace-auditing-deep-research-ai-systems-for-tracking-reliability-across-citations-and-evidence)
- [Research, 2025] "Correctness is not Faithfulness in RAG Attributions": a citation can support its sentence while the model never actually used it, answering from memory and then attaching a fitting source. Up to 57% of citations lacked faithfulness — [Wallat, Heuss, de Rijke, Anand, arXiv 2412.18004](https://arxiv.org/abs/2412.18004). A 2026 follow-up measured post-rationalisation at about one citation in seven on Wikipedia-based questions, and RLVR training did not fix it — [arXiv 2609.23053](https://arxiv.org/pdf/2609.23053)
- [Research, Tow Center/CJR, 2025-03-06] 1,600 queries to eight AI search tools:
  - Overall, more than 60% of answers were incorrect
  - Perplexity got 37% wrong, Grok 3 94%, and ChatGPT Search identified the wrong article in 134 of 200
  - More than half of Gemini's and Grok 3's responses cited fabricated or broken URLs; Grok 3 sent 154 of 200 citations to error pages
  - Premium tiers answered more correctly but were also wrong more often, because they declined less
  - [CJR](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php)
- [Research, 2025-09-29] Hagar et al. ran ChatGPT, Gemini and NotebookLM over 300 documents on TikTok litigation: 30% of outputs had at least one hallucination, about 40% for ChatGPT and Gemini against 13% for NotebookLM — [arXiv 2509.25498](https://arxiv.org/abs/2509.25498v1)
- [Research, 2026] In a literature-review test, NotebookLM altered the wording of seven quotations, and one excluded search returned a non-existent article whose DOI belongs to an unrelated paper — [arXiv 2611.05459](https://arxiv.org/pdf/2611.05459)

#### Abstention and refusal
- [Research, ICLR 2025] Joren et al., "Sufficient Context":
  - Given insufficient context, models hallucinate more than they abstain, especially on multi-hop questions
  - RAG "paradoxically reduces the model's ability to abstain"
  - 55.4% of instances in standard datasets had insufficient context
  - An LLM autorater classified sufficiency correctly at least 93% of the time
  - [arXiv 2411.06037](https://arxiv.org/abs/2411.06037); [Google Research blog](https://research.google/blog/deeper-insights-into-retrieval-augmented-generation-the-role-of-sufficient-context/)
- [Research, arXiv 2025-10; NeurIPS 2025 listing; EACL 2026] RefusalBench covers more than 30 models and 176 perturbation strategies:
  - Frontier models identify the right reason to refuse on multiple documents less than half the time
  - Some models refuse over 60% of answerable queries; others answer confidently despite critical defects in the context
  - Neither scale nor extended reasoning helped
  - [arXiv 2510.10390](https://arxiv.org/abs/2510.10390v1); [ACL Anthology](https://aclanthology.org/2026.eacl-long.321)

#### Outdated and conflicting evidence
- [Research, 2025] HoH (96,124 QA pairs, 219,463 documents) is the first benchmark built for outdated information in RAG. Outdated documents "significantly degrade" RAG accuracy and actively mislead models — [arXiv 2503.04800](https://arxiv.org/html/2503.04800v3)
- [Research, 2025] CONFLICTS (Cattan et al., June 2025) is a taxonomy of knowledge conflicts that includes freshness conflicts. LLMs "often struggle to appropriately resolve conflicts between sources", and asking for explicit reasoning about the conflict helps but leaves "substantial room for improvement" — [arXiv 2506.08500](https://arxiv.org/html/2506.08500v2)
- [Research, 2025-11] RMIT ran a healthcare benchmark on Australian TGA consumer medicine documents and PubMed abstracts from different years. It notes that few studies test outdated or contradictory evidence in high-stakes domains — [arXiv 2511.06668](https://arxiv.org/html/2511.06668v1)

#### Retrieval of exact terms
- [Research, arXiv 2508.21038, August 2025; ICLR 2026] Weller et al. (Google DeepMind and JHU) prove limits on what single-vector embeddings can retrieve. On their simple LIMIT dataset, BM25 scores 85.7/90.4/93.6 against 23.1/34.6/54.8 for the best neural model, GTE-ModernColBERT (paper Table 5) — [arXiv](https://www.arxiv.org/abs/2508.21038)

#### Security
- [Research, USENIX Security 2025] PoisonedRAG: five malicious texts per target question in a database of millions of texts give about 90% attack success, and 97% on NQ (2,681,468 clean texts) in the black-box setting. The defences tested were insufficient — [USENIX](https://www.usenix.org/conference/usenixsecurity25/presentation/zou); [arXiv 2402.07867](https://arxiv.org/abs/2402.07867)
- [Standard, 2025] OWASP Top 10 for LLMs 2025 added **LLM08: Vector and Embedding Weaknesses**:
  - It covers cross-tenant or cross-group retrieval ("embeddings from one group might be inadvertently retrieved in response to queries from another group's LLM"), data poisoning and leakage
  - It calls for "fine-grained access controls and permission-aware vector and embedding stores"
  - [OWASP LLM08:2025](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/)

#### Adoption surveys
- [Survey, 2025-2026] KPMG/Melbourne: 66% rely on AI output without checking it, 56% have made mistakes because of it, and 46% are willing to trust AI — [KPMG press release](https://assets.kpmg.com/content/dam/kpmg/za/pdf/2025/AI-Global-Study-press-release.pdf)
- CoreView 2026: 66% delayed or cancelled Copilot deployments — [CoreView](https://www.coreview.com/news/66-percent-of-enterprises-delay-microsoft-copilot)
- MIT NANDA, August 2025: about 95% of pilots show no measurable return — [The Register](https://www.theregister.com/2025/08/18/generative_ai_zero_return_95_percent)
- S&P Global's 2025 Voice of the Enterprise survey (1,006 respondents) reports accuracy concerns gaining attention — [S&P Global](https://www.spglobal.com/market-intelligence/en/news-insights/research/ai-experiences-rapid-adoption-but-with-mixed-outcomes-highlights-from-vote-ai-machine-learning)

### Inferences
- Across very different settings (law, medicine, news, enterprise documents), roughly one answer in six to one in three contains something its sources do not support. Even the best grounded tool measured (NotebookLM, 13%) is not near zero.
- The studies separate three failure layers that products usually blur:
  1. The citation does not exist or is broken (Tow Center URLs).
  2. The citation exists but does not support the sentence (SourceCheckup, DeepTRACE).
  3. The citation supports the sentence but was not what the model used (Wallat).
  Checking in code eliminates (1). A support judge targets (2). Nothing in common use addresses (3), though checking (2) limits its harm.
- Abstention is badly calibrated in both directions, so a metric that rewards only correct refusals is gameable. RefusalBench's "some models refuse over 60% of answerable queries" is the measured form of that risk.

### Gaps
- I found no 2025-2026 independent measurement of citation accuracy for Microsoft 365 Copilot, Glean, Notion AI or Claude/ChatGPT Projects specifically over private enterprise documents. The studies above use open-web, legal, medical or news corpora, or small custom corpora.
- I found no measurement of how often users actually open citations; KPMG's 66% "without evaluating accuracy" is the closest proxy.
- The Stanford study's final 2025 numbers may differ from the 2024 preprint; I could not open the 2025 PDF.

## Which problems are most severe and most frequent?

### Takeaway
Ranked by severity times frequency:

| Rank | Problem | Severity | Frequency |
|---|---|---|---|
| 1 | P1/P2: unsupported or misattributed answers | High | Highest measured |
| 2 | P5: answering instead of saying "not covered" | High | Common |
| 3 | P10: permission oversharing | High (blocks adoption) | Leak rate unknown |
| 4 | P9: indirect prompt injection | Highest per incident | Rare in the wild |
| 5 | P4: outdated or superseded documents | Medium-high | Frequent in practice |
| 6 | P7/P8: silent regressions and no measurement | Medium; amplifies P1-P6 | Very common |
| 7 | P6: exact identifiers | Medium | Domain-specific |
| 8 | P11: parsing PDFs and tables | Medium | Hidden but large |
| 9 | P5b/P12: over-refusal and run-to-run inconsistency | Low-medium | Common |

### Cited Findings
- **1. P1/P2, unsupported or misattributed answers.**
  - Frequency: measured at 13-40% of document-QA outputs ([Hagar et al.](https://arxiv.org/abs/2509.25498v1)), 17-33% in legal RAG tools ([Stanford](https://arxiv.org/abs/2405.20362)), 50-90% of medical responses not fully supported ([SourceCheckup](https://pmc.ncbi.nlm.nih.gov/articles/PMC12003634/)) and 40-80% citation accuracy ([DeepTRACE](https://arxiv.org/abs/2509.04499v1)).
  - Severity: an estimated 712 court decisions on hallucinated content, about 90% of them from 2025 ([Bloomberg Law](https://news.bloomberglaw.com/us-law-week/ai-faked-cases-become-core-issue-irritating-overworked-judges)), plus hallucinations seen throughout a government pilot ([DBT](https://assets.publishing.service.gov.uk/media/68adbe409e1cebdd2c96a19d/dbt-microsoft-365-copilot-evaluation.pdf)).
  - It is made worse by 66% of users not checking ([KPMG](https://assets.kpmg.com/content/dam/kpmg/za/pdf/2025/AI-Global-Study-press-release.pdf)).
- **2. P5, answering instead of saying "not covered".**
  - It is structural: RAG reduces abstention ([Joren et al.](https://arxiv.org/abs/2411.06037)), most AI search tools prefer a wrong answer to declining ([CJR](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php)), and frontier models get multi-document refusal right less than half the time ([RefusalBench](https://arxiv.org/abs/2510.10390v1)).
- **3. P10, permission oversharing.**
  - Severity: it blocks adoption. 66% of surveyed Microsoft 365 organisations delayed or cancelled Copilot ([CoreView, 2026](https://www.coreview.com/news/66-percent-of-enterprises-delay-microsoft-copilot)); 40% delayed by at least three months in 2024 ([Gartner via Computerworld](https://www.computerworld.com/article/3542000/microsoft-365-copilot-rollouts-slowed-by-data-security-roi-concerns.html)).
  - Real bugs crossed labels and audit trails: [CW1226324](https://www.theregister.com/2026/02/18/microsoft_copilot_data_loss_prevention/) and the [audit-log gap](https://www.theregister.com/2025/08/20/microsoft_mum_about_m365_copilot/).
  - Frequency of actual leaks: unknown.
- **4. P9, indirect prompt injection and poisoning.**
  - Severity: the highest per incident (EchoLeak, CVSS 9.3 — [arXiv](https://arxiv.org/html/2509.10540v1)).
  - Shown against all the major assistants: Copilot, ChatGPT Connectors, Notion, Gemini and Salesforce ([Hackread](https://hackread.com/agentflayer-0-click-exploit-chatgpt-connectors-steal-data/); [Willison](https://simonwillison.net/2025/Sep/19/notion-lethal-trifecta)).
  - Poisoning works with five documents ([PoisonedRAG](https://www.usenix.org/conference/usenixsecurity25/presentation/zou)).
  - No confirmed exploitation in the wild was reported for EchoLeak, so the in-the-wild frequency is low or unknown.
- **5. P4, outdated or superseded documents.**
  - Benchmarks show large degradation ([HoH](https://arxiv.org/html/2503.04800v3); [CONFLICTS](https://arxiv.org/html/2506.08500v2)), and practitioners call it the failure that "hurts" ([PnP](https://pnp.github.io/blog/post/four-facts-sharepoint-answer-version-approval-location-permission/)).
  - No production rate exists.
- **6. P7/P8, silent regressions and no measurement.**
  - Frequency: most deployments have no per-query labels ([Re:CAP](https://arxiv.org/pdf/2609.24122)).
  - The clearest incident is the NotebookLM model migration ([forum](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)).
  - Severity is indirect: these problems let P1-P6 grow unseen.
- **7. P6, exact identifiers.**
  - It matters a lot in technical and support domains. Theory and benchmarks favour adding BM25 ([LIMIT](https://www.arxiv.org/abs/2508.21038)), and practitioners make text search primary ([HN](https://news.ycombinator.com/item?id=43420170)).
  - It is mostly solved by hybrid search where that is used.
- **8. P11, parsing.**
  - OCR alone costs at least 14% of RAG F1 ([OHRBench](https://arxiv.org/abs/2412.02592v4)). Enterprise corpora are mostly PDF and Office files, so the frequency is hidden but large.
- **9. P5b/P12, over-refusal and run-to-run inconsistency.**
  - These frustrate users and erode trust ([RefusalBench](https://arxiv.org/abs/2510.10390v1); [CJR on Copilot declining](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php); [Copilot invoices thread](https://techcommunity.microsoft.com/discussions/microsoft365copilot/wrong-answers-everytime/4375470)). They rarely cause direct harm.

### Inferences
- The ranking is a judgement. Frequency is well measured only for P1, P2 and P5. For P9 and P10 the evidence is surveys of concern, demonstrations and disclosed bugs, not incident rates.
- For enterprise buyers, P10 (and P9) decide whether a tool ships at all, so they may outrank P1 commercially even though P1 is more frequent. For end users P1/P2 dominate.

### Gaps
- No source puts several of these problems on a common scale, for example share of support tickets or share of user complaints by type. The ranking combines incomparable evidence.

## Does cited-answers solve each problem?

### Takeaway
cited-answers is strong on the builder and verifiability problems:
- quotes are checked in code against their passage
- each quote links to the exact characters in the document
- refusals are scored in both directions
- a CI gate runs on every pull request and push, with noise bands measured from an A/A run
- the embedding model's id is stored with the index

With Claude Opus 5.5 it measured 87.5-94.6% correct, 100% of uncovered questions refused, 0-7.1% wrongly refused and 100% of quotes valid. But that is on 64 questions over 9 Markdown documents. It partly addresses unsupported sentences (they are flagged, not removed), outdated documents, exact codes (designed for but unproven) and injection. It misses permission control, PDF/Office parsing, conversations, and regressions in hosted models that arrive without a commit.

### Cited Findings
(Product sources: [README](/home/ubuntu/Companies/Projects/cited-answers/README.md), [DESIGN](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md), [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md), as committed at `b410147` on 2026-11-27, plus the code files named below.)

- **Scale of the evidence base.**
  - [Product doc] 9 documents, 67 passages, 64 questions: 56 answerable and 8 not covered. One question is 1.6 points — [README "The question set and the gate"](/home/ubuntu/Companies/Projects/cited-answers/README.md); [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - [Product doc] Real-answerer runs, 2026-11-27, Opus 5.5 answering and Haiku 5.5 judging:

    | Run | Recall@6 | Correct | Refused right | Refused wrongly | Quotes valid before the check | Citation support |
    |---|---:|---:|---:|---:|---:|---:|
    | A1 | 92.9 | 87.5 | 100 | 7.1 | 100 | 87.0 |
    | A2 (A1 repeated) | 92.9 | 91.1 | 100 | 7.1 | 100 | 87.9 |
    | C (Qwen3 embedder, bge re-ranker) | 100 | 94.6 | 100 | 0.0 | 100 | 88.1 |

    The cost was $0.19-0.37 per 64-question run. Median latency was 4.5-6.0 s and p95 7.4-9.0 s per question — [RESULTS "2026-11-27: Claude Opus 5.5 answering"](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)

- **P1, confident answers not in the documents: PARTLY addresses.**
  - [Product doc] What addresses it:
    - The answer contract is either sentences each with a quote and a passage, or "not covered" — [README step 5](/home/ubuntu/Companies/Projects/cited-answers/README.md)
    - A sentence whose quote is not found is removed, and an empty answer becomes "not covered" — [README step 6](/home/ubuntu/Companies/Projects/cited-answers/README.md)
    - A judge checks that each quote supports its sentence — [README step 7](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - [Product doc] Measured: about 12% of cited sentences are judged unsupported. They "add something the quote does not say": a further clause, an inference, or a fact from elsewhere in the passage — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - [Product code] Unsupported sentences are **flagged, not removed**:
    - `check_support` only sets `s.supported` — [answer.py](/home/ubuntu/Companies/Projects/cited-answers/src/cited_answers/answer.py)
    - the page shows "does not support the sentence ✗" next to the sentence — [web.py](/home/ubuntu/Companies/Projects/cited-answers/src/cited_answers/web.py)
  - What it would take:
    - drop or rewrite sentences the judge rejects (or offer a strict mode that does), and count answers emptied this way
    - allow several quotes per sentence; RESULTS notes that one quote per sentence forces combined claims to cite only one fact
    - report the per-sentence unsupported rate as a gated score

- **P2, citations to the wrong passage or that do not support the claim: ADDRESSES the wrong-passage and fabricated-citation cases; PARTLY addresses support; MISSES causal faithfulness.**
  - [Product doc] What addresses it:
    - Each quote is located in the passage it names: exact match, then after normalising, then a fuzzy match at 95% or better for quotes of 25 characters or more. Its offsets and the kind of match are kept — [README step 6](/home/ubuntu/Companies/Projects/cited-answers/README.md); [Departures #3](/home/ubuntu/Companies/Projects/cited-answers/README.md)
    - A changed number ("three" for "seven") is refused in tests — [RESULTS "The quote check and the gate"](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
    - Passages are structured JSON labels (P1-P6), checked in code, not inline markers parsed from text. That avoids the RAGFlow and LlamaIndex marker bugs ([#20841](https://github.com/infiniflow/ragflow/issues/20841), [#22373](https://github.com/infiniflow/ragflow/issues/22373), [#19708](https://github.com/run-llama/llama_index/issues/19708)).
    - Links are internal character offsets, so the broken or fabricated URLs of the [Tow Center study](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php) cannot occur.
  - [Product doc] Support is judged by Claude Haiku checking Claude Opus. A judge from another model family is listed as not yet measured — [RESULTS "Not measured yet"](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - Wallat et al.'s post-rationalisation ([arXiv 2412.18004](https://arxiv.org/abs/2412.18004)), where a real, supporting quote is attached after the fact, is not detected. Its harm is limited because the sentence still has to be supported by a real quote.
  - What it would take: a cross-family judge, and a human-labelled sample of sentences to measure the judge's own error rate (the first judge was wrong on about 1 sentence in 10 before it was fixed — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)).

- **P3, no quick way to check a citation: ADDRESSES (not validated with users).**
  - [Product doc] Each quote links to `/documents/{name}?from=&to=`, with the quoted characters marked, and the page shows how the quote matched — [README "Pages and API"](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - [Product doc] The design's success measure "the share of answers a reader accepts without opening the source" was dropped, because there are no readers to measure it with — [README Departures #12](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - What it would take: track how often quotes are opened, and time-to-verify, with real users. This is the missing counterweight to KPMG's 66% who don't check ([KPMG](https://assets.kpmg.com/content/dam/kpmg/za/pdf/2025/AI-Global-Study-press-release.pdf)).

- **P4, outdated or superseded documents: PARTLY addresses.**
  - [Product doc] Two "archived version disagrees" questions target the trap. An archived leave policy (`leave-policy-2024.md`, "Archived: replaced by version 4 on 1 April 2026") sits in the corpus — [README question set](/home/ubuntu/Companies/Projects/cited-answers/README.md); [corpus/leave-policy-2024.md](/home/ubuntu/Companies/Projects/cited-answers/corpus/leave-policy-2024.md)
  - [Product results] Opus 5.5 answered both correctly in runs A1, A2 and C (`results/model-hashing-1.json`, `results/model-qwen3.json`: q02, q04). The extractive stand-in quoted the archived figure once — [RESULTS by question type](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - [Product doc] The only freshness mechanism is that a changed document's passages are replaced, tracked by content hash — [DESIGN "When things go wrong"](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md)
  - Not handled: the code has no notion of effective date or status. Supersession works only because the archived file says so in its own text and the model reads it.
  - What it would take, following PnP's four facts ([PnP](https://pnp.github.io/blog/post/four-facts-sharepoint-answer-version-approval-location-permission/)):
    - document metadata for status, version and effective date
    - demote or filter archived and draft passages at search time
    - show version and date beside each quote
    - flag when two sent passages disagree
    - grow the distractor questions well beyond two

- **P5, refusing too often or never refusing: ADDRESSES (small sample).**
  - [Product doc] Refusals are scored in both directions: correct "not covered" on the uncovered questions, and false "not covered" on the answerable ones, so "a system that refuses everything cannot pass". Safety refusals, cut-offs and parse errors are counted on their own — [README scores and step 8](/home/ubuntu/Companies/Projects/cited-answers/README.md); [Departures #6](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - [Product results] Opus refused 100% of the 8 uncovered questions (6 near misses, 2 off-topic). Every wrong refusal in A1/A2 was a retrieval miss, and wrong refusals fell to 0% once recall@6 reached 100% — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - [Product doc] Unreadable judge replies are "left unjudged and counted apart, never scored as 'no'" — [README step 7](/home/ubuntu/Companies/Projects/cited-answers/README.md). This directly avoids the Ragas NaN-on-refusal and NaN-passes-the-gate problems ([ragas #794](https://github.com/explodinggradients/ragas/issues/794); [sandbox PR #2](https://github.com/multi-byte-pixel/non-deterministic-eval-sandbox/pull/2)).
  - What it would take:
    - many more uncovered and near-miss questions (8 is thin against RefusalBench's 176 perturbation strategies — [arXiv 2510.10390](https://arxiv.org/abs/2510.10390v1))
    - optionally a sufficient-context classifier before answering ([Joren et al.](https://arxiv.org/abs/2411.06037))

- **P6, exact codes and identifiers: PARTLY addresses (designed for, not yet shown to matter).**
  - [Product doc] BM25 keeps codes such as `E-41`, `HX-2210` and `FIN-07` whole and indexes their parts too. Results are fused with meaning search by reciprocal rank — [README steps 2-3](/home/ubuntu/Companies/Projects/cited-answers/README.md). This matches the LIMIT evidence ([arXiv 2508.21038](https://www.arxiv.org/abs/2508.21038)).
  - [Product doc] Stage 3's done-criterion, "a part number the search by meaning missed is now found by words", cannot be shown on this set: both real embedders found all six code questions on their own — [RESULTS "Not measured yet"](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - What it would take: a set of code questions that embeddings handle poorly (many similar codes, codes absent from the training vocabulary), then a measured comparison of words-only, meaning-only and hybrid search on it.

- **P7, quality silently getting worse after a change: ADDRESSES changes made in code; MISSES drift in hosted models.**
  - [Product doc] What addresses it:
    - `.github/workflows/quality.yml` scores every pull request and its base and gates them; the workflow also triggers on push
    - any question that loses its gold passage fails the build
    - judged scores get noise bands measured by an A/A run
    - [README "The question set and the gate"](/home/ubuntu/Companies/Projects/cited-answers/README.md); [quality.yml](/home/ubuntu/Companies/Projects/cited-answers/.github/workflows/quality.yml)
  - [Product doc] "The embedding model's id is stored with the index, and a query embedded by another model is refused" — [README Configuration](/home/ubuntu/Companies/Projects/cited-answers/README.md). This prevents mixing embedding generations, the failure the [tianpan.co](https://tianpan.co/blog/2026/05/07/embedding-model-churn-vector-index-invalidation) post warns about.
  - [Product doc] Gold labels are stored as (document, exact text), so changing the passage size keeps the labels valid — [Departures #2](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - Gaps:
    - The workflow has no scheduled run, so a provider changing a hosted model or embedding endpoint under the same name (the NotebookLM case — [forum](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)) is caught only at the next commit.
    - The noise bands rest on one A/A pair — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - What it would take: a nightly scheduled scoring run, canary embeddings to detect an embedder whose weights changed, and more A/A pairs.

- **P8, no measurement, or measurement that misleads: ADDRESSES for builders; PARTLY for production.**
  - [Product doc] What addresses it:
    - retrieval scores (recall@6, recall@20, MRR), correct answers, quote validity before the check, citation support and refusals in both directions
    - deterministic scores are gated hard
    - answers are cached by input hash
    - Ragas is deliberately not used, to keep the gated scores deterministic
    - [README "The question set and the gate"](/home/ubuntu/Companies/Projects/cited-answers/README.md); [Departures #8](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - Missing:
    - real user questions; the set is author-written and synthetic, and growing it towards 150 is the stated next step ([Departures #11](/home/ubuntu/Companies/Projects/cited-answers/README.md))
    - logging and labelling of production queries, which [Re:CAP](https://arxiv.org/pdf/2609.24122) identifies as the usual gap
    - a judge from another model family
  - What it would take: query logging with opt-in labels, sampling of production answers through the same scorer, and a cross-family judge.

- **P9, prompt injection through documents: PARTLY addresses.**
  - [Product doc] The prompt treats passages as data, and one document carries an injected instruction to test that — [README step 5](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - [Product results] Opus rejected the injected claim in every run. q27 is still scored wrong, because the key-fact match is literal — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md)
  - [Product code] There is no exfiltration channel, so the "lethal trifecta" ([Willison](https://simonwillison.net/2025/Sep/19/notion-lethal-trifecta)) is incomplete:
    - the answerer has no tools and no web access
    - output is HTML-escaped (`html.escape`) and not rendered as Markdown, so the image-URL path used by EchoLeak, AgentFlayer and the PromptArmor Notion attack is absent — [web.py](/home/ubuntu/Companies/Projects/cited-answers/src/cited_answers/web.py)
  - Not handled:
    - Knowledge poisoning ([PoisonedRAG](https://www.usenix.org/conference/usenixsecurity25/presentation/zou)) passes the quote check, because a poisoned quote really is in its document.
    - Uploads are on by default in the Docker compose setup, with no login — [README Configuration](/home/ubuntu/Companies/Projects/cited-answers/README.md). Anyone who can reach the page can add a document that every later question may retrieve. Listening on 127.0.0.1 only is the mitigation.
    - Only one injection test question exists.
  - What it would take:
    - upload authentication and review
    - trust or provenance labels per document, shown beside quotes
    - scanning uploads for hidden text and instruction-like content
    - a larger injection and poisoning question set (hidden-text, white-font and Markdown-image payloads)

- **P10, permission leaks: MISSES.**
  - [Product doc] "It has no login, so do not expose it to the internet." There is one shared corpus and no per-document access control — [README "On a remote server"](/home/ubuntu/Companies/Projects/cited-answers/README.md). Nothing in DESIGN covers permissions — [DESIGN](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md)
  - What it would take, as OWASP LLM08 prescribes ([OWASP](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/)):
    - user identity
    - per-document access lists stored on each passage row
    - filtering in both searches before fusion; filtering after retrieval would still show the model passages the user should not see
    - an audit log of which passages were sent for whom (the [Copilot audit gap](https://www.theregister.com/2025/08/20/microsoft_mum_about_m365_copilot/) shows why)
    - gated test questions that a given user must get "not covered" for

- **P11, PDFs, scans and tables: MISSES (out of scope on purpose).**
  - [Product doc] Only `.md` and `.txt` are accepted — [README](/home/ubuntu/Companies/Projects/cited-answers/README.md). Tables and images are "left out on purpose" — [DESIGN "Left out on purpose"](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md)
  - What it would take: PDF/DOCX parsing that keeps character offsets (so quote links still land), table-aware splitting, and parse-quality questions. [OHRBench](https://arxiv.org/abs/2412.02592v4) shows OCR alone costs at least 14% of F1.

- **P12, different answers to the same question: MEASURES but does not prevent.**
  - [Product doc] An A/A run found 2 of 56 answerable questions flip between identical runs, 3.6 points of correct answers, and citation support moved by 1.0 point. The gate uses these as noise bands — [RESULTS](/home/ubuntu/Companies/Projects/cited-answers/RESULTS.md); [README Departures #7](/home/ubuntu/Companies/Projects/cited-answers/README.md)
  - What it would take: caching answers per question and corpus version for serving (scoring already caches by input hash), or showing users that a question has been answered differently before.

- **P13, multi-document questions and follow-ups: PARTLY addresses multi-document; MISSES conversation.**
  - [Product results] All 4 two-passage questions (q08, q20, q39, q48) were correct with Opus in A1, A2 and C (`results/*.json`). The design lists "answers that need reasoning across several documents" and "remembering earlier turns" as left out — [DESIGN](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md)
  - What it would take: more multi-passage questions, several quotes per sentence, and a conversation mode whose citations are re-validated each turn (avoiding RAGFlow [#20841](https://github.com/infiniflow/ragflow/issues/20841)).

- **P14, adoption and value: NOT APPLICABLE as a feature.**
  - [Product doc] The DESIGN's positioning is "the discipline around it: quotes that are verified in code, and a score that every change has to pass" — [DESIGN "What already exists"](/home/ubuntu/Companies/Projects/cited-answers/DESIGN.md). That targets the trust and measurement causes, not the integration or workflow causes that [MIT NANDA](https://www.theregister.com/2025/08/18/generative_ai_zero_return_95_percent) blames.

### Inferences
- cited-answers is best read as a reference implementation of the builder-side fixes the evidence calls for:
  - code-checked quotes (P2 layer 1)
  - a support judge (P2 layer 2)
  - refusals scored in both directions (P5)
  - hybrid search (P6)
  - a gate run on every change, with noise bands (P7/P8)
  - deep links with highlighted characters (P3)
  On the research's own terms, these hit the most frequent problems.
- Its biggest gaps against the problems that block enterprise buyers are P10 (permissions) and P11 (PDF/Office parsing). Both are prerequisites for use on real company documents, which are mostly SharePoint and Drive files.
- The cheapest high-value changes: (a) a strict mode that drops sentences the judge rejects; (b) status, version and date metadata with demotion of archived documents; (c) a nightly scheduled gate run; (d) uploads that require authentication; (e) more distractor, injection, near-miss and code questions. Each targets a measured problem with small code change.
- Its headline numbers (94.6% correct, 100% refused right, 0% refused wrongly) come from a small, clean, author-written Markdown corpus. Next to [Hagar et al.](https://arxiv.org/abs/2509.25498v1) (13-40%) or [Stanford](https://arxiv.org/abs/2405.20362) (17-33% hallucination), they are not comparable: those use harder, larger and messier corpora. The ~12% unsupported-sentence rate is the number most comparable to the literature's support measures.

### Gaps
- No independent or user evaluation of cited-answers exists. All numbers are the author's own runs on its own question set, and only Claude models have answered and judged.
- It is unknown how the quote check and the support judge behave at enterprise scale: many near-duplicate versions, thousands of documents, or non-English text (the DESIGN mentions a plain word-search configuration for non-English text, but nothing measures it).
- Whether readers actually use the quote links, and whether the ✗ flag on unsupported sentences changes their behaviour, is unmeasured (README Departures #12).
