import questionary
from openai import OpenAI

def ask_user_for_details():
    selected_language = questionary.select(
        "Which programming language do you want the code in?",
        choices=["Python", "TypeScript", "COBOL", "Go"]
    ).ask()
    
    return selected_language

def ask_llm_for_code(language_argument, user_prompt):
    client = OpenAI()
    system_instruction = f"You are an expert developer. You must write code EXCLUSIVELY in {language_argument}."
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_prompt}
        ]
    )
    
    return response.choices[0].message.content


def main():
    chosen_lang = ask_user_for_details()
    user_task = input("\nWhat do you want the program to do? ")
    print(f"\n[Sending request to LLM using {chosen_lang} as instructions...]")
    ai_response = ask_llm_for_code(chosen_lang, user_task)
    print("\n--- AI Response ---")
    print(ai_response)

if __name__ == "__main__":
    main()