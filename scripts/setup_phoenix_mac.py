#!/usr/bin/env python3
"""Setup Phoenix dual setup on Mac.

Run with: uv run scripts/setup_phoenix_mac.py
"""
import subprocess
import sys
import time
import socket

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

def main():
    print("=== Phoenix Dual Setup for Mac ===\n")
    
    # Get Spark IP
    print("1. Getting Spark IP address...")
    try:
        spark_ip = run_command("ssh spark 'hostname -I | awk \"{print \\$1}\"'").split()[0]
        print(f"   Spark IP: {spark_ip}")
    except Exception as e:
        print(f"   ❌ Could not connect to Spark: {e}")
        print("   Make sure you can SSH to Spark without password")
        sys.exit(1)
    
    # Kill existing Phoenix processes
    print("\n2. Cleaning up existing Phoenix processes...")
    if check_process_running("phoenix serve"):
        print("   Killing existing Phoenix on Mac...")
        run_command("pkill -f 'phoenix serve' || true")
        time.sleep(2)
    
    if run_command(f"ssh spark 'pgrep -f phoenix serve'", check=False):
        print("   Killing existing Phoenix on Spark...")
        run_command(f"ssh spark 'pkill -f phoenix serve || true'")
        time.sleep(2)
    
    # Start Phoenix on Spark
    print("\n3. Starting Phoenix collector on Spark...")
    print("   Command: phoenix serve --host 0.0.0.0")
    run_command(
        f"ssh spark 'cd ~/projects/mini/prometheus-voice-control && "
        "nohup uv run phoenix serve --host 0.0.0.0 > /tmp/phoenix-spark.log 2>&1 &'"
    )
    print("   ✅ Phoenix collector started on Spark")
    
    # Start SSH reverse tunnel
    print("\n4. Setting up SSH reverse tunnel (Mac → Spark)...")
    print("   Command: ssh -f -R 6006:localhost:6006 spark")
    run_command("ssh -f -R 6006:localhost:6006 spark 'sleep infinity'")
    print("   ✅ SSH tunnel established")
    
    # Start Phoenix on Mac
    print("\n5. Starting Phoenix UI on Mac...")
    print("   Command: phoenix serve")
    run_command("nohup uv run phoenix serve > /tmp/phoenix-mac.log 2>&1 &")
    print("   ✅ Phoenix UI started on Mac")
    
    # Wait for services to start
    print("\n6. Waiting for services to start...")
    time.sleep(5)
    
    # Verify
    print("\n=== Verification ===")
    local_ip = get_local_ip()
    
    print(f"Mac Phoenix UI:        http://localhost:6006")
    print(f"Spark Phoenix collector: http://{spark_ip}:6006")
    print(f"Spark access to Mac UI:  http://localhost:6006 (via tunnel)")
    print(f"Mac local IP:          {local_ip}")
    
    # Check processes
    print("\n=== Process Status ===")
    if check_process_running("phoenix serve"):
        print("✅ Phoenix running on Mac")
    else:
        print("❌ Phoenix not running on Mac")
    
    if run_command(f"ssh spark 'pgrep -f phoenix serve'", check=False):
        print("✅ Phoenix running on Spark")
    else:
        print("❌ Phoenix not running on Spark")
    
    # Check tunnel
    if run_command("ssh spark 'netstat -tlnp 2>/dev/null | grep 6006'", check=False):
        print("✅ SSH tunnel active")
    else:
        print("❌ SSH tunnel not active")
    
    print("\n=== Next Steps ===")
    print("1. Configure agent to export traces to Spark:")
    print(f"   PHOENIX_ENDPOINT=http://{spark_ip}:6006")
    print("\n2. View traces:")
    print(f"   - On Mac: http://localhost:6006")
    print(f"   - On Spark: http://{spark_ip}:6006")
    print(f"   - From Spark to Mac UI: http://localhost:6006")
    print("\n3. Run agent tasks and check traces appear")

if __name__ == "__main__":
    main()