using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class ShizukuWizardLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string venvPythonW = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
            string venvPython = Path.Combine(root, ".venv", "Scripts", "python.exe");
            string srcDir = Path.Combine(root, "src");
            string adbTemp = Path.Combine(root, "work", "adb-temp");

            if (!Directory.Exists(srcDir))
            {
                MessageBox.Show(
                    "未找到 src 目录，请将 ShizukuWizard.exe 放在项目根目录中运行。",
                    "ShizukuWizard 启动失败",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            string pythonExe = null;
            bool isWindowless = false;
            if (File.Exists(venvPythonW))
            {
                pythonExe = venvPythonW;
                isWindowless = true;
            }
            else if (File.Exists(venvPython))
            {
                pythonExe = venvPython;
            }
            else
            {
                MessageBox.Show(
                    "未检测到本地虚拟环境 (.venv)。\n\n请先双击运行根目录的 download_tools.bat 完成环境初始化，再启动 ShizukuWizard.exe。",
                    "ShizukuWizard 环境未就绪",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
                return 1;
            }

            Directory.CreateDirectory(adbTemp);

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = "-X utf8 -m shizuku_wizard gui",
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = !isWindowless,
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["TEMP"] = adbTemp;
            psi.EnvironmentVariables["TMP"] = adbTemp;

            string existingPyPath = psi.EnvironmentVariables["PYTHONPATH"];
            psi.EnvironmentVariables["PYTHONPATH"] = string.IsNullOrEmpty(existingPyPath)
                ? srcDir
                : srcDir + ";" + existingPyPath;

            Process.Start(psi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "启动 ShizukuWizard 失败：\n" + ex.Message,
                "ShizukuWizard 启动失败",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}
