import os
import pyfiglet
import questionary

def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')

def main():
    clear_screen()
    RST = "\033[0m"    # Reset colors

    raw_text = pyfiglet.figlet_format("DEX-JUNIOR", font="ansi_shadow", width=150)
    print("\n")
    raw_text2 = pyfiglet.figlet_format("AI_AGENT", font="ansi_shadow", width=80)
    
    solid_banner = f"{raw_text}{raw_text2}{RST}"
    print(solid_banner)

def get_project_setup():
    ecosystem = questionary.select(
        "Select your main tech ecosystem:",
        choices=[
            "Python Ecosystem",
            "Mainframe & Enterprise Systems",
            "Frontend Web Frameworks",
            "Backend Development",
            "Data Science & AI"
        ]
    ).ask()
    
    framework = "None"
    language = "None"

    if ecosystem == "Python Ecosystem":
        language = "Python"
        framework = questionary.select(
            "Select your Python framework:",
            choices=["FastAPI", "Django", "Flask", "Streamlit", "None / Pure Python"]
        ).ask()

    elif ecosystem == "Mainframe & Enterprise Systems":
        language = questionary.select(
            "Select your Mainframe programming language:",
            choices=["COBOL", "PL/I", "Assembly", "JCL (Job Control Language)", "Java"]
        ).ask()
        framework = questionary.select(
            "Select the subsystem / environment:",
            choices=["CICS", "IMS", "DB2", "Batch Processing", "z/OS Native"]
        ).ask()

    elif ecosystem == "Frontend Web Frameworks":
        framework = questionary.select(
            "Select a frontend framework:",
            choices=["React", "Vue", "Angular", "Svelte", "Solid", "Vanilla"]
        ).ask()
        choices = ["TypeScript"] if framework == "Angular" else ["TypeScript", "JavaScript"]
        language = questionary.select(f"Select language for {framework}:", choices=choices).ask()

    elif ecosystem == "Backend Development":
        language = questionary.select(
            "Select your backend language:",
            choices=["Go", "Rust", "Node.js (JavaScript)", "Node.js (TypeScript)", "Java", "C# (.NET)"]
        ).ask()
        framework = "Standard Backend"

    elif ecosystem == "Data Science & AI":
        language = questionary.select(
            "Select your core language:",
            choices=["Python", "R", "Julia"]
        ).ask()
        framework = questionary.select(
            "Select your primary library/stack:",
            choices=["PyTorch", "TensorFlow", "Pandas / Scikit-Learn", "HuggingFace"]
        ).ask()

    return ecosystem, framework, language

if __name__ == "__main__":
    main()
    eco, fw, lang = get_project_setup()
    print(f"\n[Configured Successfully]")
    print(f"-> Ecosystem: {eco}")
    print(f"-> Language:  {lang}")
    print(f"-> Framework: {fw}")

