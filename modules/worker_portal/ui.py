"""
modules/worker_portal/ui.py
===========================
Operator Web UI for the AI Thumbnail Studio Worker Portal.
Zero-dependency single-page responsive dashboard, job inspection studio, and review workspace.
"""

PORTAL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>AI Thumbnail Studio — Worker Portal</title>
  <style>
    :root {
      --bg-primary: #0f172a;
      --bg-secondary: #1e293b;
      --bg-card: #334155;
      --border-color: #475569;
      --text-main: #f8fafc;
      --text-muted: #94a3b8;
      --accent-blue: #38bdf8;
      --accent-green: #22c55e;
      --accent-amber: #f59e0b;
      --accent-red: #ef4444;
      --accent-purple: #a855f7;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background-color: var(--bg-primary); color: var(--text-main); min-height: 100vh; display: flex; flex-direction: column; }
    
    /* Header */
    header { background: var(--bg-secondary); border-bottom: 1px solid var(--border-color); padding: 12px 24px; display: flex; justify-content: space-between; align-items: center; }
    .logo { font-size: 1.2rem; font-weight: 700; color: var(--accent-blue); display: flex; align-items: center; gap: 8px; }
    .logo-badge { background: #0284c7; color: white; font-size: 0.7rem; padding: 2px 6px; border-radius: 4px; text-transform: uppercase; }
    nav { display: flex; gap: 16px; align-items: center; }
    nav a { color: var(--text-muted); text-decoration: none; font-size: 0.9rem; font-weight: 500; cursor: pointer; }
    nav a:hover, nav a.active { color: var(--accent-blue); }
    .user-pill { background: var(--bg-card); padding: 4px 12px; border-radius: 20px; font-size: 0.85rem; display: flex; align-items: center; gap: 8px; }
    .btn-logout { background: transparent; border: 1px solid var(--border-color); color: var(--text-muted); padding: 4px 10px; border-radius: 4px; cursor: pointer; font-size: 0.8rem; }
    .btn-logout:hover { color: var(--accent-red); border-color: var(--accent-red); }

    /* Main Container */
    main { flex: 1; padding: 24px; max-width: 1400px; margin: 0 auto; width: 100%; }
    .view-section { display: none; }
    .view-section.active { display: block; }

    /* KPI Cards */
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin-bottom: 24px; }
    .kpi-card { background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 16px; cursor: pointer; transition: transform 0.1s; }
    .kpi-card:hover { transform: translateY(-2px); border-color: var(--accent-blue); }
    .kpi-title { font-size: 0.8rem; color: var(--text-muted); text-transform: uppercase; font-weight: 600; }
    .kpi-val { font-size: 1.8rem; font-weight: 700; margin-top: 8px; }

    /* Filters & Controls */
    .controls-bar { background: var(--bg-secondary); padding: 16px; border-radius: 8px; margin-bottom: 20px; display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
    input[type="text"], select { background: var(--bg-primary); border: 1px solid var(--border-color); color: var(--text-main); padding: 8px 12px; border-radius: 6px; font-size: 0.9rem; }
    input[type="text"]:focus, select:focus { outline: 1px solid var(--accent-blue); }
    .btn { background: var(--accent-blue); color: #000; border: none; padding: 8px 16px; border-radius: 6px; font-weight: 600; cursor: pointer; font-size: 0.9rem; }
    .btn:hover { opacity: 0.9; }
    .btn-green { background: var(--accent-green); color: #000; }
    .btn-amber { background: var(--accent-amber); color: #000; }
    .btn-red { background: var(--accent-red); color: #fff; }
    .btn-secondary { background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-color); }

    /* Table */
    .table-container { background: var(--bg-secondary); border-radius: 8px; border: 1px solid var(--border-color); overflow: hidden; }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th { background: var(--bg-card); text-align: left; padding: 12px 16px; color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase; }
    td { padding: 12px 16px; border-top: 1px solid var(--border-color); }
    tr:hover { background: rgba(255, 255, 255, 0.02); }
    .badge { display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; }
    .badge-QUEUED { background: #334155; color: #94a3b8; }
    .badge-ASSIGNED { background: #0369a1; color: #bae6fd; }
    .badge-PROCESSING { background: #7c2d12; color: #fdba74; }
    .badge-READY_FOR_REVIEW { background: #854d0e; color: #fde047; }
    .badge-APPROVED { background: #14532d; color: #86efac; }
    .badge-REJECTED { background: #7f1d1d; color: #fca5a5; }
    .badge-RETRY_PENDING { background: #581c87; color: #e9d5ff; }
    .badge-COMPLETED { background: #15803d; color: #bbf7d0; }
    .badge-FAILED { background: #991b1b; color: #fecaca; }

    /* Job Detail Studio */
    .studio-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-top: 16px; }
    .visual-panel, .info-panel { background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 20px; }
    .img-compare-container { display: flex; flex-direction: column; gap: 16px; }
    .img-box { background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 6px; overflow: hidden; }
    .img-box-header { padding: 8px 12px; background: var(--bg-card); font-size: 0.8rem; font-weight: 600; color: var(--text-muted); display: flex; justify-content: space-between; }
    .img-preview { width: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; }
    .tab-bar { display: flex; gap: 8px; margin-bottom: 12px; }
    .tab-btn { background: var(--bg-card); border: 1px solid var(--border-color); color: var(--text-muted); padding: 6px 12px; border-radius: 4px; cursor: pointer; font-size: 0.8rem; }
    .tab-btn.active { background: var(--accent-blue); color: #000; font-weight: 600; border-color: var(--accent-blue); }

    /* Review Action Bar */
    .action-bar { margin-top: 20px; background: var(--bg-card); padding: 16px; border-radius: 8px; display: flex; gap: 12px; align-items: center; justify-content: space-between; }
    .notes-input { width: 100%; background: var(--bg-primary); border: 1px solid var(--border-color); color: var(--text-main); padding: 8px; border-radius: 4px; margin-top: 8px; font-size: 0.85rem; }

    /* Timeline */
    .timeline { margin-top: 16px; display: flex; flex-direction: column; gap: 10px; }
    .timeline-item { border-left: 2px solid var(--border-color); padding-left: 12px; position: relative; font-size: 0.85rem; }
    .timeline-item::before { content: ""; position: absolute; left: -5px; top: 4px; width: 8px; height: 8px; border-radius: 50%; background: var(--accent-blue); }
    .timeline-meta { font-size: 0.75rem; color: var(--text-muted); margin-bottom: 2px; }

    /* Login Modal */
    .login-overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.8); display: flex; align-items: center; justify-content: center; z-index: 100; }
    .login-card { background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 32px; width: 100%; max-width: 400px; }
    .login-card h2 { margin-bottom: 8px; color: var(--accent-blue); font-size: 1.4rem; }
    .login-card p { color: var(--text-muted); font-size: 0.85rem; margin-bottom: 20px; }
    .form-group { margin-bottom: 16px; }
    .form-group label { display: block; font-size: 0.8rem; color: var(--text-muted); margin-bottom: 6px; }
    .form-group input { width: 100%; }
    .error-box { background: rgba(239, 68, 68, 0.1); border: 1px solid var(--accent-red); color: var(--accent-red); padding: 8px 12px; border-radius: 4px; font-size: 0.85rem; margin-bottom: 16px; display: none; }
  </style>
</head>
<body>

  <!-- Login Modal -->
  <div id="login-modal" class="login-overlay">
    <div class="login-card">
      <h2>Worker Portal Login</h2>
      <p>Enter your authorized operator credentials to access the studio.</p>
      <div id="login-error" class="error-box"></div>
      <form id="login-form">
        <div class="form-group">
          <label>Email Address</label>
          <input type="text" id="login-email" required placeholder="operator@thumbnailstudio.in">
        </div>
        <div class="form-group">
          <label>Password</label>
          <input type="password" id="login-password" required placeholder="••••••••">
        </div>
        <button type="submit" class="btn btn-green" style="width: 100%; padding: 10px;">Sign In</button>
      </form>
    </div>
  </div>

  <!-- Header -->
  <header>
    <div class="logo">
      <span>AI THUMBNAIL STUDIO</span>
      <span class="logo-badge">WORKER PORTAL</span>
    </div>
    <nav>
      <a id="nav-dash" class="active" onclick="showView('dashboard')">Dashboard</a>
      <a id="nav-jobs" onclick="showView('jobs')">Jobs Queue</a>
      <div id="user-display" class="user-pill" style="display: none;">
        <span id="user-name">Operator</span>
        <span id="user-role" class="badge badge-ASSIGNED">WORKER</span>
      </div>
      <button class="btn-logout" onclick="logout()">Logout</button>
    </nav>
  </header>

  <main>
    <!-- View 1: Dashboard -->
    <section id="view-dashboard" class="view-section active">
      <div class="kpi-grid">
        <div class="kpi-card" onclick="filterJobsByStatus('')">
          <div class="kpi-title">Total Ingested</div>
          <div class="kpi-val" id="stat-total">0</div>
        </div>
        <div class="kpi-card" onclick="filterJobsByStatus('ASSIGNED')">
          <div class="kpi-title">Assigned to Me</div>
          <div class="kpi-val" id="stat-assigned" style="color: var(--accent-blue);">0</div>
        </div>
        <div class="kpi-card" onclick="filterJobsByStatus('READY_FOR_REVIEW')">
          <div class="kpi-title">Ready for Review</div>
          <div class="kpi-val" id="stat-review" style="color: var(--accent-amber);">0</div>
        </div>
        <div class="kpi-card" onclick="filterJobsByStatus('COMPLETED')">
          <div class="kpi-title">Completed (N.9)</div>
          <div class="kpi-val" id="stat-completed" style="color: var(--accent-green);">0</div>
        </div>
        <div class="kpi-card" onclick="filterJobsByStatus('FAILED')">
          <div class="kpi-title">Failed / Refused</div>
          <div class="kpi-val" id="stat-failed" style="color: var(--accent-red);">0</div>
        </div>
      </div>

      <div style="display: flex; gap: 12px; margin-bottom: 16px;">
        <button class="btn btn-amber" onclick="filterJobsByStatus('READY_FOR_REVIEW')">Inspect Review-Ready Thumbnails</button>
        <button class="btn btn-secondary" onclick="showView('jobs')">View Full Pipeline Queue</button>
      </div>
    </section>

    <!-- View 2: Jobs Queue List -->
    <section id="view-jobs" class="view-section">
      <div class="controls-bar">
        <input type="text" id="filter-search" placeholder="Search title, email, video ID..." style="width: 280px;" oninput="loadJobs()">
        <select id="filter-status" onchange="loadJobs()">
          <option value="">All Statuses</option>
          <option value="QUEUED">QUEUED</option>
          <option value="ASSIGNED">ASSIGNED</option>
          <option value="PROCESSING">PROCESSING</option>
          <option value="READY_FOR_REVIEW">READY FOR REVIEW</option>
          <option value="APPROVED">APPROVED</option>
          <option value="REJECTED">REJECTED</option>
          <option value="RETRY_PENDING">RETRY PENDING</option>
          <option value="COMPLETED">COMPLETED</option>
          <option value="FAILED">FAILED</option>
        </select>
        <select id="filter-assignment" onchange="loadJobs()">
          <option value="all">All Assignments</option>
          <option value="me">Assigned to Me</option>
          <option value="unassigned">Unassigned Only</option>
        </select>
        <button class="btn btn-secondary" onclick="loadJobs()">Refresh</button>
      </div>

      <div class="table-container">
        <table>
          <thead>
            <tr>
              <th>Video ID</th>
              <th>Creator / Channel</th>
              <th>Video Title</th>
              <th>Status</th>
              <th>QA Score</th>
              <th>Assignee</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody id="jobs-table-body">
            <tr><td colspan="7" style="text-align: center; color: var(--text-muted);">Loading jobs...</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- View 3: Job Detail & Review Studio -->
    <section id="view-detail" class="view-section">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px;">
        <button class="btn btn-secondary" onclick="showView('jobs')">← Back to Queue</button>
        <div id="detail-job-badge" class="badge badge-READY_FOR_REVIEW">READY FOR REVIEW</div>
      </div>

      <div class="studio-grid">
        <!-- Visual Comparison Left Panel -->
        <div class="visual-panel">
          <div class="tab-bar">
            <button id="tab-direct" class="tab-btn active" onclick="setVisualTab('direct')">Source vs Generated</button>
            <button id="tab-composite" class="tab-btn" onclick="setVisualTab('composite')">Before/After Composite</button>
            <button id="tab-mockup" class="tab-btn" onclick="setVisualTab('mockup')">YouTube Mockup</button>
          </div>

          <div id="panel-direct" class="img-compare-container">
            <div class="img-box">
              <div class="img-box-header"><span>ORIGINAL SOURCE THUMBNAIL</span><span id="lbl-source-format">JPG</span></div>
              <img id="img-source" class="img-preview" src="" alt="Source Thumbnail">
            </div>
            <div class="img-box">
              <div class="img-box-header"><span>RE-DESIGNED THUMBNAIL CONCEPT (TEST H)</span><span id="lbl-gen-provider">Gemini Web</span></div>
              <img id="img-generated" class="img-preview" src="" alt="Generated Redesign">
            </div>
          </div>

          <div id="panel-composite" class="img-compare-container" style="display: none;">
            <div class="img-box">
              <div class="img-box-header"><span>BEFORE / AFTER COMPOSITE ARTIFACT</span></div>
              <img id="img-composite" class="img-preview" src="" alt="Before/After Composite">
            </div>
          </div>

          <div id="panel-mockup" class="img-compare-container" style="display: none;">
            <div class="img-box">
              <div class="img-box-header"><span>YOUTUBE HOMEPAGE MOCKUP (DESKTOP VIEW)</span></div>
              <img id="img-mockup" class="img-preview" src="" alt="YouTube Mockup">
            </div>
          </div>
        </div>

        <!-- Info & Decision Right Panel -->
        <div class="info-panel">
          <h3 id="detail-title" style="margin-bottom: 8px; font-size: 1.1rem;">Video Title</h3>
          <p id="detail-creator" style="color: var(--text-muted); font-size: 0.85rem; margin-bottom: 16px;">creator@example.com</p>

          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 16px; background: var(--bg-card); padding: 12px; border-radius: 6px; font-size: 0.85rem;">
            <div><strong>QA Score:</strong> <span id="detail-qa-score">--</span></div>
            <div><strong>SSIM vs Source:</strong> <span id="detail-ssim">--</span></div>
            <div><strong>Provider Route:</strong> <span id="detail-provider">--</span></div>
            <div><strong>Titan Draft ID:</strong> <span id="detail-draft-id">--</span></div>
          </div>

          <div class="action-bar">
            <div>
              <strong>Human Review Actions:</strong>
              <textarea id="review-notes" class="notes-input" rows="2" placeholder="Optional review feedback or regeneration notes..."></textarea>
            </div>
          </div>

          <div style="display: flex; gap: 10px; margin-top: 12px;">
            <button class="btn btn-green" onclick="submitReview('APPROVE')">✓ Approve Concept</button>
            <button class="btn btn-red" onclick="submitReview('REJECT')">✕ Reject Concept</button>
            <button class="btn btn-amber" onclick="submitReview('REQUEST_REGENERATION')">↻ Request Regeneration</button>
          </div>

          <div style="margin-top: 24px;">
            <h4>Job Timeline & Audit Trail</h4>
            <div id="detail-timeline" class="timeline"></div>
          </div>
        </div>
      </div>
    </section>
  </main>

  <script>
    let currentToken = sessionStorage.getItem("portal_token") || "";
    let currentWorker = null;
    let currentJobId = null;

    // View Navigation
    function showView(viewName) {
      document.querySelectorAll(".view-section").forEach(el => el.classList.remove("active"));
      document.querySelectorAll("nav a").forEach(el => el.classList.remove("active"));
      
      const target = document.getElementById("view-" + viewName);
      if (target) target.classList.add("active");
      
      const navTarget = document.getElementById("nav-" + (viewName === "dashboard" ? "dash" : "jobs"));
      if (navTarget) navTarget.classList.add("active");

      if (viewName === "dashboard") loadDashboard();
      if (viewName === "jobs") loadJobs();
    }

    // Auth Headers
    function getAuthHeaders() {
      return { "Authorization": "Bearer " + currentToken, "Content-Type": "application/json" };
    }

    // Login Form
    document.getElementById("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = document.getElementById("login-email").value;
      const password = document.getElementById("login-password").value;
      const errBox = document.getElementById("login-error");
      errBox.style.display = "none";

      try {
        const res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, password })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Login failed");

        currentToken = data.token;
        currentWorker = data.worker;
        sessionStorage.setItem("portal_token", currentToken);
        document.getElementById("login-modal").style.display = "none";
        setupUserPill();
        loadDashboard();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.style.display = "block";
      }
    });

    function setupUserPill() {
      if (currentWorker) {
        document.getElementById("user-name").textContent = currentWorker.name;
        document.getElementById("user-role").textContent = currentWorker.role;
        document.getElementById("user-display").style.display = "flex";
      }
    }

    function logout() {
      fetch("/api/auth/logout", { method: "POST", headers: getAuthHeaders() });
      currentToken = "";
      currentWorker = null;
      sessionStorage.removeItem("portal_token");
      document.getElementById("login-modal").style.display = "flex";
      document.getElementById("user-display").style.display = "none";
    }

    // Load Dashboard Stats
    async function loadDashboard() {
      try {
        const res = await fetch("/api/dashboard/stats", { headers: getAuthHeaders() });
        if (res.status === 401) return logout();
        const data = await res.json();
        document.getElementById("stat-total").textContent = data.total_jobs || 0;
        document.getElementById("stat-assigned").textContent = data.assigned_to_me || 0;
        document.getElementById("stat-review").textContent = data.review_required || 0;
        document.getElementById("stat-completed").textContent = data.completed || 0;
        document.getElementById("stat-failed").textContent = data.failed || 0;
      } catch (err) {
        console.error("Failed to load dashboard stats", err);
      }
    }

    function filterJobsByStatus(status) {
      document.getElementById("filter-status").value = status;
      showView("jobs");
    }

    // Load Jobs Queue
    async function loadJobs() {
      const search = document.getElementById("filter-search").value;
      const status = document.getElementById("filter-status").value;
      const assign = document.getElementById("filter-assignment").value;
      const tbody = document.getElementById("jobs-table-body");

      let url = `/api/jobs?search=${encodeURIComponent(search)}&status=${encodeURIComponent(status)}`;
      if (assign === "me" && currentWorker) url += `&assigned_worker_id=${currentWorker.worker_id}`;
      if (assign === "unassigned") url += `&unassigned_only=true`;

      try {
        const res = await fetch(url, { headers: getAuthHeaders() });
        if (res.status === 401) return logout();
        const jobs = await res.json();

        if (!jobs || jobs.length === 0) {
          tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-muted);">No matching jobs found.</td></tr>';
          return;
        }

        tbody.innerHTML = jobs.map(j => `
          <tr>
            <td><code>${j.video_id}</code></td>
            <td><strong>${j.channel_name || "Unknown"}</strong><br><small style="color:var(--text-muted)">${j.creator_email}</small></td>
            <td style="max-width: 250px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${j.video_title || "Untitled"}</td>
            <td><span class="badge badge-${j.status}">${j.status}</span></td>
            <td>${j.qa_score !== null ? j.qa_score.toFixed(1) : "--"}</td>
            <td>${j.assigned_worker_id ? `<small>${j.assigned_worker_id}</small>` : '<em style="color:var(--text-muted)">Unassigned</em>'}</td>
            <td>
              <button class="btn btn-secondary" style="padding: 4px 8px; font-size: 0.8rem;" onclick="openJobDetail('${j.job_id}')">Inspect</button>
            </td>
          </tr>
        `).join("");
      } catch (err) {
        tbody.innerHTML = `<tr><td colspan="7" style="color: var(--accent-red); text-align: center;">Error loading jobs: ${err.message}</td></tr>`;
      }
    }

    // Open Job Detail
    async function openJobDetail(jobId) {
      currentJobId = jobId;
      try {
        const res = await fetch(`/api/jobs/${jobId}`, { headers: getAuthHeaders() });
        if (!res.ok) throw new Error("Failed to load job detail");
        const data = await res.json();
        const job = data.job;
        const artifacts = data.artifacts || [];
        const events = data.events || [];

        document.getElementById("detail-title").textContent = job.video_title || job.video_id;
        document.getElementById("detail-creator").textContent = `${job.channel_name || "Channel"} (${job.creator_email})`;
        document.getElementById("detail-job-badge").textContent = job.status;
        document.getElementById("detail-job-badge").className = `badge badge-${job.status}`;
        document.getElementById("detail-qa-score").textContent = job.qa_score ? `${job.qa_score.toFixed(1)} / 100 (${job.qa_status || "PASS"})` : "N/A";
        document.getElementById("detail-ssim").textContent = job.ssim_vs_source ? `${job.ssim_vs_source.toFixed(4)}` : "N/A";
        document.getElementById("detail-provider").textContent = job.generation_provider || "gemini_web";
        document.getElementById("detail-draft-id").textContent = job.titan_draft_id || "None";

        // Bind Artifacts
        const srcArt = artifacts.find(a => a.artifact_type === "SOURCE_THUMBNAIL");
        const genArt = artifacts.find(a => a.artifact_type === "GENERATED_THUMBNAIL");
        const cmpArt = artifacts.find(a => a.artifact_type === "BEFORE_AFTER_COMPOSITE");
        const mockArt = artifacts.find(a => a.artifact_type === "YOUTUBE_MOCKUP");

        document.getElementById("img-source").src = srcArt ? `/api/artifacts/${srcArt.artifact_id}?token=${currentToken}` : "";
        document.getElementById("img-generated").src = genArt ? `/api/artifacts/${genArt.artifact_id}?token=${currentToken}` : "";
        document.getElementById("img-composite").src = cmpArt ? `/api/artifacts/${cmpArt.artifact_id}?token=${currentToken}` : "";
        document.getElementById("img-mockup").src = mockArt ? `/api/artifacts/${mockArt.artifact_id}?token=${currentToken}` : "";

        // Bind Events Timeline
        const tline = document.getElementById("detail-timeline");
        tline.innerHTML = events.map(e => `
          <div class="timeline-item">
            <div class="timeline-meta">${new Date(e.timestamp).toLocaleTimeString()} — <strong>${e.actor_id}</strong></div>
            <div>${e.event_type}</div>
          </div>
        `).join("");

        setVisualTab("direct");
        showView("detail");
      } catch (err) {
        alert("Error loading job: " + err.message);
      }
    }

    function setVisualTab(tab) {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      document.getElementById("panel-direct").style.display = tab === "direct" ? "flex" : "none";
      document.getElementById("panel-composite").style.display = tab === "composite" ? "flex" : "none";
      document.getElementById("panel-mockup").style.display = tab === "mockup" ? "flex" : "none";
      document.getElementById("tab-" + tab).classList.add("active");
    }

    // Submit Review
    async function submitReview(decision) {
      if (!currentJobId) return;
      const notes = document.getElementById("review-notes").value;
      try {
        const res = await fetch(`/api/jobs/${currentJobId}/review`, {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({ decision, notes })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Review submission failed");
        alert(`Review recorded: ${decision}`);
        openJobDetail(currentJobId);
      } catch (err) {
        alert("Error submitting review: " + err.message);
      }
    }

    // Auto-check auth on load
    if (currentToken) {
      fetch("/api/worker/me", { headers: getAuthHeaders() })
        .then(r => r.ok ? r.json() : null)
        .then(w => {
          if (w) {
            currentWorker = w;
            document.getElementById("login-modal").style.display = "none";
            setupUserPill();
            loadDashboard();
          } else {
            logout();
          }
        })
        .catch(() => logout());
    }
  </script>
</body>
</html>
"""
