"""Relay 127.0.0.1:<listen> in WSL to 127.0.0.1:<target> on Windows.

Each connection is carried over the stdio of a small Windows Python process (WSL interop), so no port
is exposed on a network adapter and Windows Firewall doesn't need to change.
"""
import socket, subprocess, sys, threading, time

listen, target, winpy = int(sys.argv[1]), sys.argv[2], sys.argv[3]

def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)

WINDOWS_END = r'''
import os, socket, sys, threading, msvcrt
msvcrt.setmode(0, os.O_BINARY); msvcrt.setmode(1, os.O_BINARY)
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=10); s.settimeout(None)
def up():
    while data := os.read(0, 65536):
        s.sendall(data)
    os._exit(0)
threading.Thread(target=up, daemon=True).start()
while data := s.recv(65536):
    while data:
        data = data[os.write(1, data):]
'''

def serve(client):
    win = subprocess.Popen([winpy, "-u", "-c", WINDOWS_END, target], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=None, bufsize=0, cwd="/mnt/c")
    log(f"open  win pid {win.pid}")
    def outbound():
        try:
            while data := client.recv(65536):
                win.stdin.write(data)
        except OSError as e:
            log(f"client side error {e}")
        finally:
            log(f"client finished sending, win pid {win.pid}")
            win.stdin.close()
    threading.Thread(target=outbound, daemon=True).start()
    try:
        while data := win.stdout.read(65536):
            client.sendall(data)
    except OSError as e:
        log(f"windows side error {e}")
    finally:
        log(f"close win pid {win.pid} rc {win.poll()}")
        try:
            # shutdown, not just close: the other thread is blocked in recv, so close alone sends nothing.
            client.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        client.close()
        win.kill()

srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", listen))
srv.listen()
while True:
    threading.Thread(target=serve, args=(srv.accept()[0],), daemon=True).start()
