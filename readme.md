# 🤖 Techie-JARVIS

### Your Personal AI Desktop Companion — Built by Garv Goel

\<p align="center">
&#x20; \<img src="[https://img.shields.io/badge/Python-3.11+-blue?logo=python&logoColor=white](https://img.shields.io/badge/Python-3.11+-blue?logo=python\&logoColor=white)" />
&#x20; \<img src="[https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows&logoColor=white](https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows\&logoColor=white)" />
&#x20; \<img src="[https://img.shields.io/badge/AI-Gemini-8E75B2?logo=googlegemini&logoColor=white](https://img.shields.io/badge/AI-Gemini-8E75B2?logo=googlegemini\&logoColor=white)" />
&#x20; \<img src="[https://img.shields.io/badge/Interface-3D%20Avatar-00D4FF](https://img.shields.io/badge/Interface-3D%20Avatar-00D4FF)" />
&#x20; \<img src="[https://img.shields.io/badge/Status-Active%20Development-success](https://img.shields.io/badge/Status-Active%20Development-success)" />
\</p>

\<p align="center">
&#x20; \<b>Not just another chatbot. An AI companion that can understand, interact, and help control your desktop.\</b>
\</p>

---

## 🚀 About Techie

**Techie-JARVIS** is a personal AI-powered desktop assistant designed to bring intelligent interaction, automation, and visual intelligence into a single application.

Inspired by the idea of JARVIS, Techie combines conversational AI, autonomous task execution, desktop automation, computer vision, persistent memory, and an interactive 3D avatar.

The goal is simple:

Build an AI companion that doesn't just answer questions but can understand user intent, plan tasks, interact with the computer, and provide an immersive assistant experience.

Techie is being developed as a hybrid desktop assistant with a focus on developer productivity, automation, and intelligent human-computer interaction.

## ✨ Core Features

### 🧠 AI Intelligence & Agent System

- AI-powered conversational interaction.
- Intelligent task planning and execution.
- Modular agent architecture.
- Task execution and error-handling components.
- Context-aware responses.

### 🎙️ Voice Interaction

- Voice-driven assistant experience.
- Speech-based interaction.
- AI-generated responses.
- Conversational interaction through the desktop interface.

### 🎭 Interactive 3D Avatar

- Dedicated 3D avatar interface.
- VRM-based avatar integration.
- Three.js-powered avatar rendering.
- Separate avatar window and desktop companion components.
- Foundation for real-time conversational visual interaction.

### 🖥️ Desktop Automation

- Application launching and desktop interaction.
- File management and operations.
- Command execution.
- Browser automation.
- Computer settings and system interactions.
- Screen monitoring and interaction.

### 👁️ Computer Vision

- Vision processing engine.
- Camera-based interaction.
- Screen analysis and monitoring.
- Visual assistance capabilities.
- Hand gesture interaction modules.

### 🧩 Integrated Tools

- Web search.
- Weather information.
- YouTube search and interaction.
- Messaging functionality.
- Code assistance.
- Reminder management.
- Flight search.
- Screen drawing and overlay utilities.

### 💾 Persistent Memory

- Conversation management.
- Long-term memory management.
- Memory extraction.
- Context preservation.
- Session-based conversation history.

### ⚙️ Modular Architecture

- Separate modules for actions, agents, memory, vision, and avatar.
- Extensible tool architecture.
- Independent components for easier maintenance and development.

---

## 🏗️ System Architecture

Techie follows a modular architecture that separates intelligence, execution, perception, memory, and presentation.

```text
                 ┌──────────────────────┐
                 │       USER           │
                 │  Voice / Text Input  │
                 └──────────┬───────────┘
                            │
                            ▼
                 ┌──────────────────────┐
                 │    TECHIE INTERFACE  │
                 │      ui.py           │
                 └──────────┬───────────┘
                            │
                            ▼
                 ┌──────────────────────┐
                 │    AI INTELLIGENCE   │
                 │  Planning & Reasoning│
                 └──────────┬───────────┘
                            │
                ┌───────────┼───────────┐
                ▼           ▼           ▼
           ┌────────┐  ┌────────┐  ┌────────┐
           │ Agents │  │ Memory │  │ Vision │
           └───┬────┘  └────────┘  └────────┘
               │
               ▼
        ┌───────────────┐
        │ Action System │
        │  Automation   │
        └───────┬───────┘
                │
                ▼
        ┌───────────────┐
        │ Desktop / OS  │
        │ Interactions  │
        └───────────────┘

        ┌──────────────────────┐
        │  3D AVATAR INTERFACE  │
        │  Visual Interaction  │
        └──────────────────────┘
```

## 🛠️ Technology Stack

| Component               | Technology                      |
| ----------------------- | ------------------------------- |
| Core Development        | Python                          |
| AI Intelligence         | Google Gemini                   |
| Desktop Interface       | Python GUI                      |
| Avatar Rendering        | Three.js                        |
| Avatar Model            | VRM                             |
| Frontend Components     | HTML, CSS, JavaScript           |
| Computer Vision         | Python vision modules           |
| Agent Architecture      | Modular Python agents           |
| Memory System           | Python-based persistent storage |
| Development Environment | VS Code                         |

## 📁 Project Structure

```text
Techie-JARVIS/
│
├── actions/
│   ├── browser_control.py
│   ├── computer_control.py
│   ├── file_controller.py
│   ├── open_app.py
│   ├── reminder.py
│   ├── screen_processor.py
│   └── ...
│
├── agent/
│   ├── error_handler.py
│   ├── executor.py
│   ├── planner.py
│   └── task_queue.py
│
├── avatar/
│   ├── avatar_window.py
│   ├── desktop_pet.py
│   ├── avatar.bundle.js
│   ├── avatar_src.js
│   ├── index.html
│   ├── techie.vrm
│   └── techie_vrm.js
│
├── config/
│
├── core/
│
├── desktop/
│   ├── calculator_project/
│   └── web_calculator/
│
├── memory/
│   ├── memory_extractor.py
│   ├── memory_manager.py
│   ├── config_manager.py
│   └── conversation_manager.py
│
├── tests/
│
├── vision/
│   └── engine.py
│
├── main.py
├── ui.py
├── setup.py
├── requirements.txt
├── CHANGELOG_bugfixes.md
└── readme.md
```

*The structure represents the main project modules; individual files may evolve as development continues.*

---

## ⚡ Getting Started

### 1. Prerequisites

Make sure you have:

- Windows 10 or Windows 11.
- Python 3.11 recommended.
- Git.
- A working microphone for voice interaction.
- Internet connectivity for cloud AI services.
- Google Gemini API key.

### 2. Clone the Repository

```bash
git clone https://github.com/Garv3068/Techie-JARVIS.git

cd Techie-JARVIS
```

### 3. Create a Virtual Environment

```bash
python -m venv .venv
```

Activate it:

**Windows PowerShell:**

```powershell
.venv\Scripts\Activate.ps1
```

### 4. Install Dependencies

```bash
python -m pip install --upgrade pip

pip install -r requirements.txt
```

### 5. Configure API Credentials

Obtain a Gemini API key from:

[https://aistudio.google.com/apikey](https://aistudio.google.com/apikey)

Configure the required credentials using the project's configuration mechanism.

**Important:** Never upload API keys, credentials, or personal configuration files to GitHub.

### 6. Launch Techie

If using the project's setup script:

```bash
python setup.py
```

Then launch:

```bash
python main.py
```

Follow the application's setup instructions if additional configuration is required.

---

## 🔐 Security & Privacy

Techie is designed as a desktop-first assistant with local computer interaction.

Security considerations:

- Keep API credentials outside public source control.
- Exclude `.env` and private configuration files.
- Avoid exposing personal conversation history.
- Review automation permissions before executing system-level actions.
- Validate commands before allowing the assistant to execute them.

---

## 🧪 Development & Testing

Techie is under active development.

The repository includes a dedicated testing directory for checking individual components and integrations.

To run the available tests:

```bash
python -m pytest tests/
```

Some tests may require additional configuration, dependencies, or external services.

---

## 🗺️ Development Roadmap

Techie is an evolving project. The following are development directions rather than claims of completed functionality.

- [x] Modular desktop assistant architecture.
- [x] AI-powered conversational foundation.
- [x] Agent planning and execution modules.
- [x] Persistent memory foundation.
- [x] Desktop automation modules.
- [x] Computer vision module foundation.
- [x] Dedicated 3D avatar integration.
- [x] Real-time avatar lip synchronization.
- [x] More natural live voice conversations.
- [x] Improved autonomous multi-step workflows.
- [x] Advanced memory retrieval and personalization.
- [x] Better visual understanding and screen interaction.
- [ ] Enhanced security and permission management.
- [ ] More developer-focused integrations.

---

## 💡 Project Vision

The long-term vision is to transform Techie into a personal AI operating companion.

An assistant that can:

- Understand natural language.
- Observe and interpret the desktop environment.
- Remember previous interactions.
- Plan and execute complex tasks.
- Assist with software development.
- Interact through a visually engaging 3D avatar.
- Adapt to the user's workflow over time.

The objective is not simply to build another AI chatbot, but to explore how intelligent agents can become a practical part of everyday computing.

---

## 👨‍💻 Creator

**Garv Goel**

Student Developer | AI & ML Enthusiast | Builder

I enjoy building practical AI-powered applications, experimenting with intelligent agents, and exploring the intersection of automation and human-computer interaction.

Techie-JARVIS is one of my ongoing experiments in building a more capable personal AI assistant.

- GitHub: [@Garv3068](https://github.com/Garv3068)
- Project Repository: [Techie-JARVIS](https://github.com/Garv3068/Techie-JARVIS)

---

\<p align="center">
&#x20; \<b>Built with curiosity, Python, and a vision for intelligent computing.\</b>
&#x20; \<br/>
&#x20; \<i>"The future of computing is not just interacting with machines. It's collaborating with them."\</i>
\</p>

\<p align="center">
&#x20; ⭐ If you find this project interesting, consider starring the repository!
\</p>
