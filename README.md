# unitwatch

Minimalistischer `systemd`-Watchdog für Linux-Server. Überwacht kritische Dienste und sendet bei einem Absturz sofort die letzten 15 Zeilen aus `journalctl` plus RAM-, Disk- und Load-Werte an Discord oder Telegram.

## Zwei Betriebsmodi
1. **Daemon-Modus (`unitwatch.service`)**: Überwacht alle Dienste aus `config.json` im Intervall und meldet sowohl Ausfälle als auch Wiederherstellungen.
2. **Event-Modus (`OnFailure=unitwatch@%n.service`)**: Kann direkt in beliebige `systemd`-Services eingehängt werden, um ohne Polling bei einem Crash sofort zu alarmieren.

## Installation (Debian/Ubuntu)
```bash
sudo mkdir -p /etc/unitwatch
sudo cp unitwatch.py /usr/local/bin/unitwatch.py
sudo chmod +x /usr/local/bin/unitwatch.py
sudo cp config.example.json /etc/unitwatch/config.json
sudo cp systemd/unitwatch.service systemd/unitwatch@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now unitwatch.service
```
