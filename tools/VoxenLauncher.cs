using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Windows.Forms;
using System.Text;
using System.Threading;

public static class VoxenDeployment {
    public sealed class Lease : IDisposable {
        public string Error;
        Mutex mutex;
        public Lease(string error) { Error=error; }
        public Lease(Mutex value) { mutex=value; }
        public void Dispose() { if(mutex!=null) {mutex.ReleaseMutex();mutex.Dispose();mutex=null;} }
    }
    public static string Name(string root) {
        using(var hash=SHA256.Create())
            return "Local\\Voxen-Deploy-"+BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(
                Path.GetFullPath(root).TrimEnd('\\','/').ToLowerInvariant()))).Replace("-","").ToLowerInvariant();
    }
    public static Lease Enter(string root) {
        string marker=Path.Combine(root,".voxen-deploying");
        if(File.Exists(marker)) {
            try {
                if((File.GetAttributes(marker)&FileAttributes.ReparsePoint)!=0) return new Lease("Недопустимый deployment marker.");
                string[] lines=File.ReadAllLines(marker,Encoding.UTF8);
                string token=Environment.GetEnvironmentVariable("VOXEN_DEPLOY_QA_TOKEN")??"";
                string data=Environment.GetEnvironmentVariable("VOXEN_QA_DATA_DIR")??"";
                if(lines.Length==3 && System.Text.RegularExpressions.Regex.IsMatch(lines[0],"^[0-9a-f]{32}$") &&
                   lines[1]=="evidence/deploy-"+lines[0] && System.Text.RegularExpressions.Regex.IsMatch(token,"^[0-9a-f]{64}$")) {
                    string actual=Path.GetFullPath(Path.IsPathRooted(data)?data:Path.Combine(root,data));
                    string expected=Path.GetFullPath(Path.Combine(root,lines[1]));
                    string current=expected;
                    while(!String.Equals(current,Path.GetFullPath(root).TrimEnd('\\','/'),StringComparison.OrdinalIgnoreCase)) {
                        if(Directory.Exists(current) && (File.GetAttributes(current)&FileAttributes.ReparsePoint)!=0)
                            return new Lease("QA-каталог не должен проходить через ссылки.");
                        current=Path.GetDirectoryName(current);
                        if(current==null) return new Lease("Недопустимый QA-каталог.");
                    }
                    using(var hash=SHA256.Create()) {
                        string digest=BitConverter.ToString(hash.ComputeHash(Encoding.ASCII.GetBytes(token))).Replace("-","").ToLowerInvariant();
                        if(digest==lines[2] && String.Equals(actual,expected,StringComparison.OrdinalIgnoreCase)) {
                            // A token left behind by a crashed deployer is not
                            // a standing permission to bypass its marker.
                            using(var active=new Mutex(false,Name(root))) {
                                bool free=false;
                                try {free=active.WaitOne(0);} catch(AbandonedMutexException) {free=true;}
                                if(free) {active.ReleaseMutex();return new Lease("QA-транзакция больше не активна.");}
                            }
                            return new Lease((string)null);
                        }
                    }
                }
            } catch(Exception) { return new Lease("Не удалось проверить состояние обновления."); }
            return new Lease("Обновление Voxen не завершено. Выполните проверку или восстановление транзакции.");
        }
        var mutex=new Mutex(false,Name(root));
        bool acquired=false;
        try {acquired=mutex.WaitOne(0);} catch(AbandonedMutexException) {acquired=true;}
        if(!acquired) {mutex.Dispose();return new Lease("Voxen используется другим процессом или обновляется.");}
        return new Lease(mutex);
    }
}

public static class VoxenPrerequisites {
    public const string MicrosoftUrl="https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist";
    public static readonly Version Minimum=new Version(14,51,36247,0);
    static readonly string[] Libraries={"vcruntime140.dll","vcruntime140_1.dll","vcruntime140_threads.dll",
        "msvcp140.dll","msvcp140_1.dll","msvcp140_2.dll","msvcp140_atomic_wait.dll","msvcp140_codecvt_ids.dll","concrt140.dll"};
    public static string Missing(string systemDirectory) {
        foreach(string name in Libraries) {
            string path=Path.Combine(systemDirectory,name);
            if(!File.Exists(path)) return name;
            var info=FileVersionInfo.GetVersionInfo(path);
            var version=new Version(info.FileMajorPart,info.FileMinorPart,info.FileBuildPart,info.FilePrivatePart);
            if(version<Minimum) return name+" ("+version+")";
        }
        return null;
    }
    public static void PrepareNumpy(string root,string systemDirectory) {
        // The official NumPy wheel imports this delvewheel filename. Copy the
        // user's installed compatible Microsoft DLL locally without editing a
        // PE binary or installing/changing any system component. Never package it.
        string source=Path.Combine(systemDirectory,"msvcp140.dll");
        string folder=Path.Combine(root,"runtime","python","Lib","site-packages","numpy.libs");
        string target=Path.Combine(folder,"msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll");
        if(File.Exists(target)) {
            using(var hash=SHA256.Create())
            using(var a=File.OpenRead(source))
            using(var b=File.OpenRead(target))
                if(BitConverter.ToString(hash.ComputeHash(a))==BitConverter.ToString(hash.ComputeHash(b))) return;
        }
        if(!Directory.Exists(folder)) throw new DirectoryNotFoundException("Не найдены библиотеки NumPy.");
        string current=folder;
        while(!String.Equals(current,root.TrimEnd(Path.DirectorySeparatorChar),StringComparison.OrdinalIgnoreCase)) {
            if((File.GetAttributes(current)&FileAttributes.ReparsePoint)!=0) throw new IOException("Недопустимая ссылка в каталоге runtime.");
            current=Path.GetDirectoryName(current);
            if(current==null) throw new IOException("Недопустимый каталог runtime.");
        }
        string temporary=target+"."+Guid.NewGuid().ToString("N")+".tmp";
        try {
            File.Copy(source,temporary,false);
            using(var hash=SHA256.Create())
            using(var a=File.OpenRead(source))
            using(var b=File.OpenRead(temporary))
                if(BitConverter.ToString(hash.ComputeHash(a))!=BitConverter.ToString(hash.ComputeHash(b)))
                    throw new IOException("Не удалось проверить локальную копию Microsoft Runtime.");
            if(File.Exists(target)) File.Replace(temporary,target,null);
            else File.Move(temporary,target);
        } finally {if(File.Exists(temporary)) File.Delete(temporary);}
    }
}

static class VoxenLauncher {
    [STAThread]
    static int Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory;
        try {
            using(var deployment=VoxenDeployment.Enter(root)) {
            bool status=args.Length==1 && args[0]=="--deployment-status";
            if(deployment.Error!=null) {
                if(!status) MessageBox.Show(deployment.Error,"Voxen — обновление",MessageBoxButtons.OK,MessageBoxIcon.Information);
                return 3;
            }
            if(status) return 0;
            string missing=VoxenPrerequisites.Missing(Environment.SystemDirectory);
            if(missing!=null) {
                var answer=MessageBox.Show("Для Voxen нужен Microsoft Visual C++ Redistributable x64 14.51.36247 или новее.\n"+
                    "Не найден или устарел: "+missing+".\n\nОткрыть официальный сайт Microsoft? Установку вы выполняете самостоятельно; Voxen ничего не устанавливает.",
                    "Voxen — необходим Microsoft Runtime",MessageBoxButtons.YesNo,MessageBoxIcon.Information);
                if(answer==DialogResult.Yes) Process.Start(new ProcessStartInfo(VoxenPrerequisites.MicrosoftUrl){UseShellExecute=true});
                return 2;
            }
            string python=Path.Combine(root,"runtime","python","pythonw.exe");
            if(!File.Exists(python)) throw new FileNotFoundException("Не найден внутренний Python runtime.");
            if(!File.Exists(Path.Combine(root,"bootstrap.py")) || !File.Exists(Path.Combine(root,"frontend","dist","index.html")))
                throw new FileNotFoundException("Папка Voxen неполная: не найдены bootstrap.py или frontend/dist/index.html.");
            VoxenPrerequisites.PrepareNumpy(root,Environment.SystemDirectory);
            var start=new ProcessStartInfo(python,"-I \""+Path.Combine(root,"bootstrap.py")+"\"");
            foreach(string arg in args) {
                if(arg.Contains("\"") || arg.EndsWith("\\")) throw new ArgumentException("Некорректный аргумент запуска.");
                start.Arguments += " \"" + arg + "\"";
            }
            start.WorkingDirectory=root;
            start.UseShellExecute=false;
            start.CreateNoWindow=true;
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables.Remove("PYTHONHOME");
            using(var process=Process.Start(start)) {process.WaitForExit();return process.ExitCode;}
            }
        } catch(Exception error) {
            MessageBox.Show(error.Message,"Voxen — ошибка запуска",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
