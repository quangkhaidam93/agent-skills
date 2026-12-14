class Agskills < Formula
  desc "CLI & TUI manager for agent-skills"
  homepage "https://github.com/quangkhaidam93/agent-skills"
  version "0.1.0"
  license "MIT"

  on_macos do
    if Hardware::CPU.arm?
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-aarch64-apple-darwin.tar.gz"
      sha256 "8553abc4d14b411c60a8b38894fc26a96178a947983dd41b38f883c1d9d95721"
    else
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-x86_64-apple-darwin.tar.gz"
      sha256 "c8ff68604868d4b36f76d5368ae0c6478ea7ade952d4ac3903378154f47d4d4d"
    end
  end

  on_linux do
    if Hardware::CPU.intel?
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-x86_64-unknown-linux-gnu.tar.gz"
      sha256 "7bd84437949ac74a0d2bacb1dd3b93e02f127fe8abde015c76d3a451b5252c2a"
    end
  end

  def install
    bin.install "agskills"
  end

  test do
    assert_match "agskills", shell_output("#{bin}/agskills --version")
  end
end
