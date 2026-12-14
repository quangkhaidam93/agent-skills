class Agskills < Formula
  desc "CLI & TUI manager for agent-skills"
  homepage "https://github.com/quangkhaidam93/agent-skills"
  version "0.1.0"
  license "MIT"

  on_macos do
    if Hardware::CPU.arm?
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-aarch64-apple-darwin.tar.gz"
      sha256 "REPLACE_WITH_ARM64_SHA256"
    else
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-x86_64-apple-darwin.tar.gz"
      sha256 "REPLACE_WITH_X86_64_SHA256"
    end
  end

  on_linux do
    if Hardware::CPU.intel?
      url "https://github.com/quangkhaidam93/agent-skills/releases/download/v#{version}/agskills-v#{version}-x86_64-unknown-linux-gnu.tar.gz"
      sha256 "REPLACE_WITH_LINUX_X86_64_SHA256"
    end
  end

  def install
    bin.install "agskills"
  end

  test do
    assert_match "agskills", shell_output("#{bin}/agskills --version")
  end
end
