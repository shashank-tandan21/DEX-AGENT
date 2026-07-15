import os
import questionary
from openai import OpenAI

# Initialize OpenAI client
client = OpenAI()

# --- FUNCTION 1: GETS THE USER INPUT & RETURNS IT ---
def ask_user_for_details():
    selected_language = questionary.select(
        "Which programming language do you want the code in?",
        choices=["Python", "TypeScript", "COBOL", "Go"]
    ).ask()
    
    # We return it so the rest of the script can use it
    return selected_language


# --- FUNCTION 2: ACCEPTS THE LANGUAGE AS AN INPUT ARGUMENT & CALLS THE LLM ---
def ask_llm_for_code(language_argument, user_prompt):
    
    # We dynamically insert the passed argument into the system prompt string
    system_instruction = f"You are an expert developer. You must write code EXCLUSIVELY in {language_argument}."
    
    # Pass the system instruction and user prompt to the model
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_prompt}
        ]
    )
    
    return response.choices[0].message.content


# --- MAIN RUNNER CODE ---
def main():
    # 1. Get the language from the user (Function 1 returns this)
    chosen_lang = ask_user_for_details()
    
    # 2. Ask what they want the program to do
    user_task = input("\nWhat do you want the program to do? ")
    
    print(f"\n[Sending request to LLM using {chosen_lang} as instructions...]")
    
    # 3. Pass both values into Function 2
    ai_response = ask_llm_for_code(chosen_lang, user_task)
    
    # 4. Print the final code response from the AI
    print("\n--- AI Response ---")
    print(ai_response)

if __name__ == "__main__":
    main()