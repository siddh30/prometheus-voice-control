#!/usr/bin/env python3
"""Local fake site for evaluation: job-listing-style pages.

Serves static HTML pages that look like a job board.
No external dependencies. Run with: uv run python scripts/serve_fake_site.py

Pages served:
- / → job listings index
- /jobs/python → Python job listings
- /jobs/remote → Remote job listings
- /jobs/remote-python → Remote + Python combined
- /job/1 → individual job detail
- /job/2 → individual job detail
- /job/3 → individual job detail
"""

import http.server
import socketserver
import sys
from pathlib import Path

PORT = 8765

JOBS = [
    {
        "id": 1,
        "title": "Senior Python Engineer",
        "company": "TechCorp",
        "location": "Remote",
        "salary": "$180,000 - $220,000",
        "tags": ["python", "remote", "senior"],
        "description": "Build scalable Python services for our platform. 5+ years Python required.",
        "posted": "2 days ago",
    },
    {
        "id": 2,
        "title": "ML Engineer",
        "company": "DataAI",
        "location": "San Francisco, CA",
        "salary": "$200,000 - $250,000",
        "tags": ["python", "ml", "adk", "google"],
        "description": "Deploy ML models using Google ADK. Experience with Qwen models preferred.",
        "posted": "5 days ago",
    },
    {
        "id": 3,
        "title": "Backend Developer",
        "company": "StartupXYZ",
        "location": "Remote",
        "salary": "$150,000 - $180,000",
        "tags": ["python", "remote", "backend"],
        "description": "REST APIs, PostgreSQL, Redis. Python 3.11+ required.",
        "posted": "1 week ago",
    },
    {
        "id": 4,
        "title": "Frontend Engineer",
        "company": "WebCo",
        "location": "New York, NY",
        "salary": "$140,000 - $170,000",
        "tags": ["javascript", "react", "frontend"],
        "description": "React, TypeScript, modern CSS. No Python required.",
        "posted": "3 days ago",
    },
    {
        "id": 5,
        "title": "Python Developer",
        "company": "CloudNet",
        "location": "Remote",
        "salary": "$160,000 - $190,000",
        "tags": ["python", "remote", "cloud"],
        "description": "AWS, Docker, Kubernetes. Python 3.12+ required.",
        "posted": "4 days ago",
    },
    {
        "id": 6,
        "title": "AI Research Engineer",
        "company": "DeepMind",
        "location": "London, UK",
        "salary": "£120,000 - £150,000",
        "tags": ["python", "ai", "research", "google"],
        "description": "Research and publish. Python, PyTorch. Google ADK experience a plus.",
        "posted": "1 day ago",
    },
    {
        "id": 7,
        "title": "DevOps Engineer",
        "company": "InfraCo",
        "location": "Austin, TX",
        "salary": "$130,000 - $160,000",
        "tags": ["devops", "kubernetes", "ci-cd"],
        "description": "CI/CD pipelines, monitoring. Some Python scripting.",
        "posted": "6 days ago",
    },
    {
        "id": 8,
        "title": "Junior Python Developer",
        "company": "CodeStart",
        "location": "Remote",
        "salary": "$90,000 - $110,000",
        "tags": ["python", "remote", "junior"],
        "description": "Learn and grow. Python basics required. Remote-friendly.",
        "posted": "2 weeks ago",
    },
]


def render_index():
    """Render the job listings index page."""
    rows = []
    for job in JOBS:
        rows.append(f"""
        <tr>
            <td><a href="/job/{job['id']}">{job['title']}</a></td>
            <td>{job['company']}</td>
            <td>{job['location']}</td>
            <td>{job['salary']}</td>
            <td>{job['posted']}</td>
        </tr>
        """)

    return f"""<!DOCTYPE html>
<html>
<head><title>Job Board</title></head>
<body>
    <h1>Job Board</h1>
    <nav>
        <a href="/jobs/python">Python Jobs</a> |
        <a href="/jobs/remote">Remote Jobs</a> |
        <a href="/jobs/remote-python">Remote Python Jobs</a>
    </nav>
    <table border="1">
        <tr>
            <th>Title</th>
            <th>Company</th>
            <th>Location</th>
            <th>Salary</th>
            <th>Posted</th>
        </tr>
        {''.join(rows)}
    </table>
</body>
</html>
"""


def render_python_jobs():
    """Render Python-only job listings."""
    python_jobs = [j for j in JOBS if "python" in j["tags"]]
    rows = []
    for job in python_jobs:
        rows.append(f"""
        <tr>
            <td><a href="/job/{job['id']}">{job['title']}</a></td>
            <td>{job['company']}</td>
            <td>{job['location']}</td>
            <td>{job['salary']}</td>
        </tr>
        """)

    return f"""<!DOCTYPE html>
<html>
<head><title>Python Jobs</title></head>
<body>
    <h1>Python Jobs</h1>
    <table border="1">
        <tr>
            <th>Title</th>
            <th>Company</th>
            <th>Location</th>
            <th>Salary</th>
        </tr>
        {''.join(rows)}
    </table>
</body>
</html>
"""


def render_remote_jobs():
    """Render remote job listings."""
    remote_jobs = [j for j in JOBS if "remote" in j["tags"]]
    rows = []
    for job in remote_jobs:
        rows.append(f"""
        <tr>
            <td><a href="/job/{job['id']}">{job['title']}</a></td>
            <td>{job['company']}</td>
            <td>{job['location']}</td>
            <td>{job['salary']}</td>
        </tr>
        """)

    return f"""<!DOCTYPE html>
<html>
<head><title>Remote Jobs</title></head>
<body>
    <h1>Remote Jobs</h1>
    <table border="1">
        <tr>
            <th>Title</th>
            <th>Company</th>
            <th>Location</th>
            <th>Salary</th>
        </tr>
        {''.join(rows)}
    </table>
</body>
</html>
"""


def render_remote_python_jobs():
    """Render remote + Python job listings."""
    filtered = [j for j in JOBS if "remote" in j["tags"] and "python" in j["tags"]]
    rows = []
    for job in filtered:
        rows.append(f"""
        <tr>
            <td><a href="/job/{job['id']}">{job['title']}</a></td>
            <td>{job['company']}</td>
            <td>{job['salary']}</td>
        </tr>
        """)

    return f"""<!DOCTYPE html>
<html>
<head><title>Remote Python Jobs</title></head>
<body>
    <h1>Remote Python Jobs</h1>
    <table border="1">
        <tr>
            <th>Title</th>
            <th>Company</th>
            <th>Salary</th>
        </tr>
        {''.join(rows)}
    </table>
</body>
</html>
"""


def render_job_detail(job_id):
    """Render a single job detail page."""
    job = next((j for j in JOBS if j["id"] == job_id), None)
    if not job:
        return "<!DOCTYPE html><html><body><h1>Job not found</h1></body></html>"

    return f"""<!DOCTYPE html>
<html>
<head><title>{job['title']} - {job['company']}</title></head>
<body>
    <h1>{job['title']}</h1>
    <h2>{job['company']}</h2>
    <p><strong>Location:</strong> {job['location']}</p>
    <p><strong>Salary:</strong> {job['salary']}</p>
    <p><strong>Posted:</strong> {job['posted']}</p>
    <h3>Description</h3>
    <p>{job['description']}</p>
    <h3>Tags</h3>
    <p>{', '.join(job['tags'])}</p>
    <p><a href="/">← Back to all jobs</a></p>
</body>
</html>
"""


class JobBoardHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler for the job board."""

    def do_GET(self):
        if self.path == "/":
            content = render_index()
        elif self.path == "/jobs/python":
            content = render_python_jobs()
        elif self.path == "/jobs/remote":
            content = render_remote_jobs()
        elif self.path == "/jobs/remote-python":
            content = render_remote_python_jobs()
        elif self.path.startswith("/job/"):
            try:
                job_id = int(self.path.split("/job/")[1])
                content = render_job_detail(job_id)
            except (ValueError, IndexError):
                content = "<!DOCTYPE html><html><body><h1>Invalid job ID</h1></body></html>"
        else:
            content = "<!DOCTYPE html><html><body><h1>404 Not Found</h1></body></html>"
            self.send_response(404)

        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.send_header("Content-Length", str(len(content.encode())))
        self.end_headers()
        self.wfile.write(content.encode())

    def log_message(self, format, *args):
        """Suppress default logging."""
        pass


def main():
    """Start the fake job board server."""
    with socketserver.TCPServer(("", PORT), JobBoardHandler) as httpd:
        print(f"Fake job board serving at http://localhost:{PORT}")
        print("Pages:")
        print(f"  http://localhost:{PORT}/")
        print(f"  http://localhost:{PORT}/jobs/python")
        print(f"  http://localhost:{PORT}/jobs/remote")
        print(f"  http://localhost:{PORT}/jobs/remote-python")
        print(f"  http://localhost:{PORT}/job/1")
        print(f"  http://localhost:{PORT}/job/2")
        print(f"  http://localhost:{PORT}/job/3")
        print("\nPress Ctrl+C to stop")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down")


if __name__ == "__main__":
    main()