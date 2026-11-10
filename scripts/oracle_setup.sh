#!/bin/bash
set -e

echo "=================================================="
echo "🚀 Oracle Cloud Always Free 24/7 Bot Deployer"
echo "=================================================="

# Install Docker & Docker Compose if missing
if ! command -v docker &> /dev/null; then
    echo "📦 Installing Docker & dependencies..."
    sudo apt-get update -y
    sudo apt-get install -y ca-certificates curl gnupg lsb-release
    sudo mkdir -p /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg --yes
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
    sudo apt-get update -y
    sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    sudo usermod -aG docker ubuntu || true
fi

# Clone or Update Repository
REPO_DIR="$HOME/ahc-bot"
if [ ! -d "$REPO_DIR" ]; then
    echo "📥 Cloning GitHub Repository..."
    git clone https://github.com/christopherpasion/ahc-bot.git "$REPO_DIR"
else
    echo "🔄 Fetching latest code updates..."
    cd "$REPO_DIR"
    if [ -f "$REPO_DIR/onboarding.db" ] && [ -f "$REPO_DIR/scripts/backup_database.py" ] && command -v python3 &> /dev/null; then
        echo "💾 Creating pre-update online SQLite backup..."
        python3 "$REPO_DIR/scripts/backup_database.py" "$REPO_DIR/onboarding.db" "$REPO_DIR/backups"
    fi
    git pull origin main
fi

cd "$REPO_DIR"

# Start Discord Bot Service via Docker Compose
echo "🤖 Launching 24/7 Discord Bot container..."
sudo docker compose up --build -d

echo "=================================================="
echo "✅ SUCCESS! Discord Bot is running 24/7!"
echo "=================================================="
sudo docker compose ps
