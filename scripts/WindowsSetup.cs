// Compiled with the Windows .NET Framework compiler. No PowerShell profile or shell commands.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32;

internal static class WindowsSetup
{
    const string Expected = "__PAYLOAD_SHA256__";
    const string PersonalFile = "desktop-client.json";
    const string PublicFile = "public-client-id.txt";
    static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    static readonly string Runtime = Path.Combine(Local, "ObsidianAgent", "runtime", Expected.Substring(0, 20));
    static readonly string App = Path.Combine(Runtime, "app");

    static string Hash(Stream input)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    static void Regular(string path)
    {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("설치 경로에 연결된 파일이나 폴더가 있습니다.");
    }

    static void Folder(string path)
    {
        Directory.CreateDirectory(path);
        Regular(path);
    }

    // Existing source files may already be used by another client. Never replace them.
    static void InstallSources(ZipArchive zip)
    {
        foreach (var entry in zip.Entries)
        {
            if (entry.FullName == PersonalFile || entry.FullName == PublicFile) continue;
            var parts = entry.FullName.Split('/');
            if (parts[0] != "app") throw new InvalidDataException();
            string dir = Runtime;
            for (int i = 0; i < parts.Length - 1; i++)
            {
                dir = Path.Combine(dir, parts[i]);
                Folder(dir);
            }
            string path = Path.Combine(dir, entry.Name);
            using (var input = entry.Open())
            {
                if (File.Exists(path))
                {
                    Regular(path);
                    using (var prior = File.OpenRead(path))
                        if (Hash(prior) != Hash(input))
                            throw new IOException("기존 설치 파일이 수정되어 덮어쓰지 않았습니다.");
                    continue;
                }
                string stage = Path.Combine(dir, Path.GetRandomFileName());
                using (var file = new FileStream(stage, FileMode.CreateNew, FileAccess.Write))
                    input.CopyTo(file);
                File.Move(stage, path);
            }
        }
    }

    static int Run(string file, string args, bool probe = false)
    {
        var start = new ProcessStartInfo(file, args) {
            WorkingDirectory = App, UseShellExecute = false, RedirectStandardError = probe
        };
        using (var process = Process.Start(start))
        {
            if (probe) process.StandardError.ReadToEnd();
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    static IEnumerable<string> Candidates()
    {
        foreach (string home in new[] { Path.Combine(Local, "Python"), Path.Combine(Local, "Programs", "Python") })
        {
            if (!Directory.Exists(home)) continue;
            foreach (string dir in Directory.GetDirectories(home, "Python*"))
                yield return Path.Combine(dir, "python.exe");
        }
        foreach (var hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
        {
            using (var core = hive.OpenSubKey(@"SOFTWARE\Python\PythonCore"))
            {
                if (core == null) continue;
                foreach (string version in core.GetSubKeyNames())
                {
                    using (var key = core.OpenSubKey(version + @"\InstallPath"))
                    {
                        if (key == null) continue;
                        string dir = key.GetValue(null) as string;
                        if (!String.IsNullOrEmpty(dir)) yield return Path.Combine(dir, "python.exe");
                    }
                }
            }
        }
    }

    static string FindPython()
    {
        foreach (string candidate in Candidates())
        {
            if (!Path.IsPathRooted(candidate) || !File.Exists(candidate)) continue;
            try
            {
                if (Run(candidate, "-I -c \"import sys,venv,tkinter;sys.exit(sys.version_info < (3,11))\"", true) == 0)
                    return candidate;
            }
            catch (System.ComponentModel.Win32Exception) { }
        }
        return null;
    }

    static void CheckRuntime(string python)
    {
        if (Run(python, "-I -c \"from mcp.server.fastmcp import FastMCP,Context;import google_auth_oauthlib,tkinter\"", true) != 0)
            throw new IOException("MCP 또는 Google 인증 모듈을 시작할 수 없습니다. 설치 상태를 확인하세요.");
    }

    static string Python()
    {
        var ready = Path.Combine(Runtime, "ready");
        if (File.Exists(ready))
        {
            Regular(ready);
            Guid id;
            if (!Guid.TryParseExact(File.ReadAllText(ready), "N", out id)) throw new InvalidDataException();
            string env = Path.Combine(Runtime, "venv-" + id.ToString("N"));
            Regular(env);
            Regular(Path.Combine(env, "Scripts"));
            string existing = Path.Combine(env, "Scripts", "python.exe");
            Regular(existing);
            CheckRuntime(existing);
            return existing;
        }

        string python = FindPython();
        if (python == null)
        {
            Console.WriteLine("Python 3.13을 현재 사용자 계정에 설치합니다.");
            string winget = Path.Combine(Local, "Microsoft", "WindowsApps", "winget.exe");
            if (!File.Exists(winget) || Run(winget, "install --id Python.Python.3.13 --exact --source winget " +
                  "--scope user --silent --disable-interactivity") != 0 || (python = FindPython()) == null)
                throw new IOException("Python 3.11 이상과 Tcl/Tk를 설치한 뒤 다시 실행하세요.");
        }
        // A venv embeds its own absolute location. Publish only its ID after a successful install.
        string suffix = Guid.NewGuid().ToString("N");
        string target = Path.Combine(Runtime, "venv-" + suffix);
        string interpreter = Path.Combine(target, "Scripts", "python.exe");
        Console.WriteLine("전용 Python 환경과 필수 패키지를 설치합니다. 인터넷 연결이 필요합니다.");
        if (Run(python, "-I -m venv \"" + target + "\"") != 0 ||
            Run(interpreter, "-I -m pip --isolated --disable-pip-version-check install --no-input --quiet .[drive,desktop]") != 0)
            throw new IOException("필수 패키지를 설치하지 못했습니다. 연결을 확인한 뒤 다시 실행하세요.");
        CheckRuntime(interpreter);
        string pending = Path.Combine(Runtime, suffix);
        File.WriteAllText(pending, suffix);
        File.Move(pending, ready);
        return interpreter;
    }

    // The sole top-level entry selects the login path. A release check must never
    // accept an installer containing the private desktop client, even by mistake.
    static string Validate(ZipArchive zip)
    {
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var entry in zip.Entries)
        {
            var name = entry.FullName;
            if (!names.Add(name) || (name != PersonalFile && name != PublicFile &&
                                     !name.StartsWith("app/", StringComparison.Ordinal)))
                throw new InvalidDataException();
            foreach (string part in name.Split('/'))
                if (part == "." || part == ".." || part.Length == 0 ||
                    part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) throw new InvalidDataException();
        }
        foreach (var file in new[] { "app/obsidian_agent/new_pc.py", "app/server.py",
                                     "app/pilot_hook.py", "app/pyproject.toml" })
            if (zip.GetEntry(file) == null) throw new InvalidDataException();
        var idFile = zip.GetEntry(PublicFile);
        if ((idFile == null) == (zip.GetEntry(PersonalFile) == null)) throw new InvalidDataException();
        if (idFile == null) return null;
        if (idFile.Length > 300) throw new InvalidDataException();
        using (var input = new StreamReader(idFile.Open(), Encoding.ASCII, false))
        {
            string id = input.ReadToEnd();
            if (!Regex.IsMatch(id, @"\A[A-Za-z0-9][A-Za-z0-9_-]{0,254}\.apps\.googleusercontent\.com\z"))
                throw new InvalidDataException();
            return id;
        }
    }

    static int Launch(ZipArchive zip, string publicId)
    {
        if (String.IsNullOrEmpty(Local)) throw new IOException("사용자 폴더를 찾을 수 없습니다.");
        Folder(Path.Combine(Local, "ObsidianAgent"));
        Folder(Path.GetDirectoryName(Runtime));
        Folder(Runtime);
        using (new FileStream(Path.Combine(Runtime, "setup.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None))
        {
            InstallSources(zip);
            string python = Python();
            Console.WriteLine("Google 로그인과 설정을 시작합니다.");
            if (publicId != null)
                return Run(python, "-E -s -B -X utf8 -m obsidian_agent.new_pc --public-client-id " + publicId);
            string client = Path.Combine(Runtime, "desktop-" + Guid.NewGuid().ToString("N") + ".json");
            var file = new FileStream(client, FileMode.CreateNew, FileAccess.Write);
            try
            {
                using (file)
                using (var src = zip.GetEntry(PersonalFile).Open()) src.CopyTo(file);
                return Run(python, "-E -s -B -X utf8 -m obsidian_agent.new_pc --client \"" + client + "\"");
            }
            finally { File.Delete(client); }
        }
    }

    static int Main(string[] args)
    {
        bool publicOnly = args.Length == 1 && args[0] == "--verify-public";
        bool verify = publicOnly || (args.Length == 1 && args[0] == "--verify");
        if (!verify && args.Length != 0) return 2;
        try
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            if (!verify) Console.WriteLine("Obsidian Agent 설치 파일을 확인합니다.");
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
            {
                if (Hash(resource) != Expected) throw new InvalidDataException("설치 파일이 손상되었습니다.");
                resource.Position = 0;
                using (var zip = new ZipArchive(resource, ZipArchiveMode.Read))
                {
                    string publicId = Validate(zip);
                    if (publicOnly && publicId == null)
                        throw new InvalidDataException("개인용 설치 파일은 공개 배포할 수 없습니다.");
                    if (verify) { Console.WriteLine("OK"); return 0; }
                    if (Launch(zip, publicId) == 0) return 0;
                    Console.Error.WriteLine("설치 또는 복원이 완료되지 않았습니다.");
                }
            }
        }
        catch (Exception error) { Console.Error.WriteLine("설치 중단 - " + error.Message); }
        if (!verify && !Console.IsInputRedirected)
        {
            Console.WriteLine("아무 키나 누르면 창이 닫힙니다.");
            Console.ReadKey(true);
        }
        return 1;
    }
}
