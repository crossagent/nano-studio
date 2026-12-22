#include "StudioViewport.h"
#include "Components/SkeletalMeshComponent.h"
#include "Editor.h"
#include "EditorViewportClient.h"
#include "EngineUtils.h"
#include "ImageUtils.h"
#include "Misc/FileHelper.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, StudioViewport)

namespace
{
    // The dedicated preview process opens exactly one character asset editor.
    FEditorViewportClient* FindViewport(AActor* Actor)
    {
        if (!GEditor || !IsValid(Actor)) return nullptr;
        for (auto* Client : GEditor->GetAllViewportClients())
        {
            if (Client && Client->Viewport && Client->GetWorld() == Actor->GetWorld()
                && Client->GetWorld()->WorldType == EWorldType::EditorPreview)
                return Client;
        }
        return nullptr;
    }
}

AActor* UStudioViewportLibrary::CreatorActor()
{
    if (!GEditor) return nullptr;
    AActor* Found = nullptr;
    for (auto* Client : GEditor->GetAllViewportClients())
    {
        if (!Client || !Client->Viewport || !Client->GetWorld()
            || Client->GetWorld()->WorldType != EWorldType::EditorPreview) continue;
        for (TActorIterator<AActor> It(Client->GetWorld()); It; ++It)
        {
            bool Body = false, Face = false;
            TInlineComponentArray<USkeletalMeshComponent*> Components(*It);
            for (auto* Mesh : Components)
            {
                if (!Mesh || !Mesh->GetSkeletalMeshAsset()) continue;
                Body |= Mesh->GetFName() == TEXT("Body") && Mesh->DoesSocketExist(TEXT("neck_01"));
                Face |= Mesh->GetFName() == TEXT("Face");
            }
            if (Body && Face)
            {
                if (Found && Found != *It) return nullptr;
                Found = *It;
            }
        }
    }
    return Found;
}

FIntPoint UStudioViewportLibrary::FrameCreator(AActor* Actor, FVector Center, FVector Direction, float Radius, float HorizontalFov)
{
    auto* Client = FindViewport(Actor);
    if (!Client || Direction.IsNearlyZero() || Radius <= 0 || HorizontalFov <= 0 || HorizontalFov >= 179)
        return FIntPoint::ZeroValue;
    const FIntPoint Size = Client->Viewport->GetSizeXY();
    if (Size.X < 256 || Size.Y < 256) return FIntPoint::ZeroValue;
    const float Distance = Radius * FMath::Max(1.f, float(Size.X) / Size.Y)
        / FMath::Tan(FMath::DegreesToRadians(HorizontalFov * .5f));
    Client->ViewFOV = HorizontalFov;
    Client->ToggleOrbitCamera(false);
    Client->SetViewRotation((-Direction).Rotation());
    Client->SetViewLocationForOrbiting(Center, Distance);
    Client->Invalidate();
    return Size;
}

bool UStudioViewportLibrary::CaptureCreator(AActor* Actor, FIntPoint ExpectedSize)
{
    auto* Client = FindViewport(Actor);
    const FString Dir = FPlatformMisc::GetEnvironmentVariable(TEXT("STUDIO_PREVIEW_DIR"));
    if (!Client || Dir.IsEmpty() || Client->Viewport->GetSizeXY() != ExpectedSize) return false;
    TArray<FColor> Pixels;
    if (!Client->Viewport->ReadPixels(Pixels) || Pixels.Num() != ExpectedSize.X * ExpectedSize.Y) return false;
    for (auto& Pixel : Pixels) Pixel.A = 255;
    TArray64<uint8> Png;
    FImageUtils::PNGCompressImageArray(ExpectedSize.X, ExpectedSize.Y, Pixels, Png);
    return !Png.IsEmpty() && FFileHelper::SaveArrayToFile(Png, *(Dir / TEXT("render.png")));
}
