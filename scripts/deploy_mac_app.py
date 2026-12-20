#!/usr/bin/env python3
"""Deploy Prometheus Voice Control as a Mac app.

This script sets up the complete production environment:
- vLLM server on Spark (Qwen4-35B-A3B)
- Phoenix dual setup (Mac UI + Spark collector)
- SSH tunnels for communication
- Verification of all services

Run with: uv run scripts/deploy_mac_app.py
"""
import subprocess
import sys
import time
import socket
import requests

def run_command(cmd, check=True):
    """Run shell command and return output."""
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if check and result.returncode != 0:
        print(f"Error: {result.stderr}")
        sys.exit(1)
    return result.stdout.strip()

def get_local_ip():
    """Get local IP address."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def check_process_running(pattern):
    """Check if process matching pattern is running."""
    result = subprocess.run(
        f"pgrep -f '{pattern}'",
        shell=True,
        capture_output=True
    )
    return result.returncode == 0

def check_service(url, timeout=5):
    """Check if a service is responding."""
    try:
        response = requests.get(url, timeout=timeout)
        return response.status_code == 200
    except Exception:
        return False

def setup_vllm(spark_ip):
    """Set up vLLM server on Spark."""
    print("\n=== Setting up vLLM on Spark ===")
    
    # Check if vLLM is already running
    if check_service(f"http://{spark_ip}:8000/health"):
        print("✅ vLLM already running on Spark")
        return
    
    # Start vLLM
    print("Starting vLLM server on Spark...")
    vllm_cmd = (
        "cd ~/projects/mini/prometheus-voice-control && "
        "nohup uv run vllm serve Qwen/Qwen4-35B-A3B "
        "--host 0.0.0.0 --port 8000 "
        "--api-key not-needed "
        "> /tmp/vllm.log 2>&1 &"
    )
    run_command(f"ssh spark '{vllm_cmd}'")
    
    # Wait for vLLM to start
    print("Waiting for vLLM to start (this may take 2-3 minutes)...")
    for i in range(60):
        if check_service(f"http://{spark_ip}:8000/health"):
            print("✅ vLLM server started")
            return
        time.sleep(3)
        if i % 10 == 0:
            print(f"   Still waiting... ({i*3}s)")
    
    print("❌ vLLM failed to start")
    sys.exit(1)

def setup_phoenix(spark_ip):
    """Set up Phoenix dual setup."""
    print("\n=== Setting up Phoenix ===")
    
    # Start Phoenix on Spark
    print("Starting Phoenix collector on Spark...")
    phoenix_cmd = (
        "cd ~/projects/mini/prometheus-voice-control && "
        "nohup uv run phoenix serve --host 0.0.0.0 "
        "> /tmp/phoenix-spark.log 2>&1 &"
    )
    run_command(f"ssh spark '{phoenix_cmd}'")
    
    # Start SSH reverse tunnel
    print("Setting up SSH reverse tunnel (Mac → Spark)...")
    run_command("ssh -f -R 6006:localhost:6006 spark 'sleep infinity'")
    
    # Start Phoenix on Mac
    print("Starting Phoenix UI on Mac...")
    run_command("nohup uv run phoenix serve > /tmp/phoenix-mac.log 2>&1 &")
    
    # Wait for services
    time.sleep(5)
    
    # Verify
    if check_process_running("phoenix serve"):
        print("✅ Phoenix running on Mac")
    else:
        print("❌ Phoenix not running on Mac")
    
    if run_command(f"ssh spark 'pgrep -f phoenix serve'", check=False):
        print("✅ Phoenix running on Spark")
    else:
        print("❌ Phoenix not running on Spark")

def verify_setup(spark_ip):
    """Verify all services are working."""
    print("\n=== Verifying Setup ===")
    
    # Check vLLM
    if check_service(f"http://{spark_ip}:8000/health"):
        print("✅ vLLM server running")
    else:
        print("❌ vLLM server not responding")
    
    # Check Phoenix
    if check_service(f"http://{spark_ip}:6006"):
        print("✅ Phoenix collector running on Spark")
    else:
        print("❌ Phoenix collector not responding")
    
    if check_service("http://localhost:6006"):
        print("✅ Phoenix UI running on Mac")
    else:
        print("❌ Phoenix UI not responding")
    
    # Check SSH tunnel
    if run_command("ssh spark 'netstat -tlnp 2>/dev/null | grep 6006'", check=False):
        print("✅ SSH tunnel active")
    else:
        print("❌ SSH tunnel not active")

def main():
    print("=== Prometheus Voice Control - Mac App Deployment ===\n")
    
    # Get Spark IP
    print("1. Connecting to Spark...")
    try:
        spark_ip = run_command("ssh spark 'hostname -I | awk \"{print \\$1}\"'").split()[0]
        print(f"   Spark IP: {spark_ip}")
    except Exception as e:
        print(f"   ❌ Could not connect to Spark: {e}")
        print("   Make sure you can SSH to Spark without password")
        sys.exit(1)
    
    # Set up vLLM
    setup_vllm(spark_ip)
    
    # Set up Phoenix
    setup_phoenix(spark_ip)
    
    # Verify
    verify_setup(spark_ip)
    
    # Show configuration
    local_ip = get_local_ip()
    print("\n=== Configuration ===")
    print(f"vLLM endpoint:     http://{spark_ip}:8000/v1")
    print(f"Phoenix (Mac):     http://localhost:6006")
    print(f"Phoenix (Spark):   http://{spark_ip}:6006")
    print(f"Mac local IP:      {local_ip}")
    
    print("\n=== Next Steps ===")
    print("1. Update config.yaml:")
    print(f"   agent.adk.model: Qwen4-35B-A3B")
    print(f"   litellm.api_base: http://{spark_ip}:8000/v1")
    print(f"   litellm.api_key: not-needed")
    print("\n2. Run the app:")
    print("   uv run voicectl")
    print("\n3. Use Ctrl+F10 to activate voice mode")
    print("\n4. Check Phoenix for traces:")
    print(f"   http://localhost:6006")

if __name__ == "__main__":
    main()